"""Train several models, export the best one to ONNX and register it in MLflow."""
import json
import os

import mlflow
import numpy as np
import onnxruntime as ort
import optuna
import pandas as pd
from mlflow import MlflowClient
from onnxmltools.convert.xgboost.operator_converters.XGBoost import convert_xgboost
from skl2onnx import convert_sklearn, update_registered_converter
from skl2onnx.common.data_types import FloatTensorType, StringTensorType
from skl2onnx.common.shape_calculator import calculate_linear_classifier_output_shapes
from sklearn.base import clone
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
)
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, PowerTransformer
from xgboost import XGBClassifier

DATA_PATH = "data/clean_sessions.csv"
MODEL_NAME = "netq-drop"
CATEGORICAL = ["region", "operator"]
NUMERIC = ["latency_ms", "throughput_mbps", "hour"]

TRIALS = int(os.getenv("TRIALS", "25"))  # Optuna trials per model
SEED = 42

# skl2onnx does not know XGBoost, so register its converter.
update_registered_converter(
    XGBClassifier, "XGBoostXGBClassifier",
    calculate_linear_classifier_output_shapes, convert_xgboost,
    options={"nocl": [True, False], "zipmap": [True, False, "columns"]},
)


def logistic_regression(trial):
    return LogisticRegression(
        C=trial.suggest_float("C", 0.01, 100, log=True), max_iter=1000
    )


def random_forest(trial):
    return RandomForestClassifier(
        n_estimators=100,
        max_depth=trial.suggest_int("max_depth", 4, 10),
        min_samples_leaf=trial.suggest_int("min_samples_leaf", 5, 100, log=True),
        random_state=SEED, n_jobs=-1,
    )


def hist_gradient_boosting(trial):
    return HistGradientBoostingClassifier(
        max_depth=trial.suggest_int("max_depth", 2, 5),
        learning_rate=trial.suggest_float("learning_rate", 0.02, 0.2, log=True),
        min_samples_leaf=trial.suggest_int("min_samples_leaf", 20, 200, log=True),
        l2_regularization=trial.suggest_float("l2_regularization", 0.1, 30, log=True),
        random_state=SEED,
    )


def xgboost(trial):
    return XGBClassifier(
        n_estimators=trial.suggest_int("n_estimators", 100, 600, step=50),
        max_depth=trial.suggest_int("max_depth", 1, 5),
        learning_rate=trial.suggest_float("learning_rate", 0.02, 0.2, log=True),
        min_child_weight=trial.suggest_float("min_child_weight", 1, 50, log=True),
        subsample=trial.suggest_float("subsample", 0.5, 1.0),
        colsample_bytree=trial.suggest_float("colsample_bytree", 0.5, 1.0),
        reg_lambda=trial.suggest_float("reg_lambda", 0.1, 30, log=True),
        random_state=SEED, n_jobs=-1,
    )


MODELS = [logistic_regression, random_forest, hist_gradient_boosting, xgboost]


def build_pipeline(model) -> Pipeline:
    steps = [("impute", SimpleImputer(strategy="median"))]
    # The linear model needs skewed values (latency, throughput) made symmetric.
    # Trees do not, and it would add float32 differences in ONNX.
    if isinstance(model, LogisticRegression):
        steps.append(("power", PowerTransformer()))
    numeric = Pipeline(steps)
    preprocess = ColumnTransformer([
        ("categorical", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL),
        ("numeric", numeric, NUMERIC),
    ], sparse_threshold=0)  # dense output: XGBoost reads sparse zeros as missing
    return Pipeline([("preprocess", preprocess), ("model", model)])


def load_splits():
    """Time-based split: oldest 80% for training, newest 20% for testing."""
    df = pd.read_csv(DATA_PATH, parse_dates=["timestamp"]).sort_values("timestamp")
    df[NUMERIC] = df[NUMERIC].astype(np.float32)
    split = int(len(df) * 0.8)
    return df.iloc[:split], df.iloc[split:]


def to_onnx(pipeline: Pipeline):
    inputs = [(name, StringTensorType([None, 1])) for name in CATEGORICAL]
    inputs += [(name, FloatTensorType([None, 1])) for name in NUMERIC]
    options = {id(pipeline.named_steps["model"]): {"zipmap": False}}
    return convert_sklearn(
        pipeline, initial_types=inputs, options=options,
        target_opset={"": 17, "ai.onnx.ml": 3},
    )


def onnx_probabilities(onnx_model, df: pd.DataFrame) -> np.ndarray:
    session = ort.InferenceSession(onnx_model.SerializeToString())
    feed = {name: df[[name]].to_numpy().astype(str) for name in CATEGORICAL}
    feed.update({name: df[[name]].to_numpy(np.float32) for name in NUMERIC})
    return session.run(None, feed)[1][:, 1]


def best_threshold(labels: pd.Series, probabilities: np.ndarray) -> float:
    """Return the probability cut-off with the highest F1 score."""
    precision, recall, thresholds = precision_recall_curve(labels, probabilities)
    f1 = 2 * precision * recall / np.maximum(precision + recall, 1e-9)
    return float(thresholds[np.argmax(f1[:-1])])


def evaluate(labels, probabilities, threshold: float, prefix: str) -> dict:
    predicted = probabilities >= threshold
    return {
        f"{prefix}_pr_auc": average_precision_score(labels, probabilities),
        f"{prefix}_accuracy": accuracy_score(labels, predicted),
        f"{prefix}_precision": precision_score(labels, predicted, zero_division=0),
        f"{prefix}_recall": recall_score(labels, predicted),
        f"{prefix}_f1": f1_score(labels, predicted),
    }


def cross_validate(model, train: pd.DataFrame):
    """Time-based cross-validation: always train on the past, score on the future."""
    features = CATEGORICAL + NUMERIC
    scores, gaps, labels, probabilities = [], [], [], []
    for past, future in TimeSeriesSplit(4, test_size=len(train) // 7).split(train):
        fit, held_out = train.iloc[past], train.iloc[future]
        pipeline = build_pipeline(clone(model)).fit(fit[features], fit["dropped"])
        predicted = pipeline.predict_proba(held_out[features])[:, 1]
        score = average_precision_score(held_out["dropped"], predicted)
        fit_score = average_precision_score(
            fit["dropped"], pipeline.predict_proba(fit[features])[:, 1]
        )
        scores.append(score)
        gaps.append(fit_score - score)
        labels.append(held_out["dropped"])
        probabilities.append(predicted)
    return (np.mean(scores), np.mean(gaps),
            pd.concat(labels), np.concatenate(probabilities))


def tune(build, train: pd.DataFrame) -> dict:
    """Search the hyperparameters with Optuna, then evaluate the best settings."""
    study = optuna.create_study(
        direction="maximize", sampler=optuna.samplers.TPESampler(seed=SEED)
    )
    study.optimize(lambda trial: cross_validate(build(trial), train)[0], TRIALS)

    model = build(optuna.trial.FixedTrial(study.best_params))
    score, gap, labels, probabilities = cross_validate(model, train)
    threshold = best_threshold(labels, probabilities)
    metrics = evaluate(labels, probabilities, threshold, "cv")
    metrics.update(cv_pr_auc=score, overfit_gap=gap)
    return {"name": build.__name__, "score": score, "params": study.best_params,
            "model": model, "threshold": threshold, "metrics": metrics}


def drift_reference(train: pd.DataFrame) -> dict:
    """Describe the training data, so the drift check can compare requests with it."""
    reference = {}
    for name in CATEGORICAL:
        share = train[name].value_counts(normalize=True)
        # The last share is for categories that were never seen
        reference[name] = {"categories": list(share.index), "shares": [*share, 0.0]}
    for name in ["latency_ms", "throughput_mbps"]:
        values = train[name].dropna()
        edges = np.unique(values.quantile(np.arange(0.1, 1.0, 0.1)))
        bins = np.searchsorted(edges, values, side="right")
        shares = np.bincount(bins, minlength=len(edges) + 1) / len(values)
        reference[name] = {"edges": edges.tolist(), "shares": shares.tolist()}
    return reference


def champion_score(test: pd.DataFrame) -> float:
    """Score the current champion on the same test data as the new model."""
    try:
        champion = mlflow.onnx.load_model(f"models:/{MODEL_NAME}@champion")
    except mlflow.exceptions.MlflowException as error:
        if error.error_code in ("RESOURCE_DOES_NOT_EXIST", "INVALID_PARAMETER_VALUE"):
            return 0.0  # no champion yet
        raise
    return average_precision_score(test["dropped"], onnx_probabilities(champion, test))


def main() -> None:
    mlflow.set_tracking_uri(os.getenv("MLFLOW_TRACKING_URI", "sqlite:///mlflow.db"))
    mlflow.set_experiment("network-quality-insights")
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    train, test = load_splits()
    features = CATEGORICAL + NUMERIC

    # 1. Tune every model with cross-validation on the training data (40k).
    results = []
    for build in MODELS:
        result = tune(build, train)
        print(f"tuned {result['name']}: cv_pr_auc={result['score']:.4f}", flush=True)
        with mlflow.start_run(run_name=result["name"]):
            mlflow.log_params({"model": result["name"], **result["params"]})
            mlflow.log_param("threshold", round(result["threshold"], 4))
            mlflow.log_metrics(result["metrics"])
        results.append(result)
    columns = ["cv_pr_auc", "cv_accuracy", "cv_precision", "cv_recall",
               "cv_f1", "overfit_gap"]
    table = pd.DataFrame([r["metrics"] for r in results],
                         index=[r["name"] for r in results])
    print(table[columns].round(3).to_string())

    # 2. Train the winner on all training data, test on unseen data (10k).
    best = max(results, key=lambda result: result["score"])
    final = build_pipeline(best["model"]).fit(train[features], train["dropped"])
    onnx_model = to_onnx(final)

    probabilities = onnx_probabilities(onnx_model, test)
    expected = final.predict_proba(test[features])[:, 1]
    if not np.allclose(probabilities, expected, atol=1e-4):
        raise RuntimeError("ONNX output differs from the scikit-learn output")
    metrics = evaluate(test["dropped"], probabilities, best["threshold"], "test")

    # 3. Register the model and promote it only if it beats the champion.
    client = MlflowClient()
    previous = champion_score(test)
    with mlflow.start_run(run_name=f"{best['name']}-onnx"):
        mlflow.log_params({"model": best["name"], **best["params"]})
        mlflow.log_metrics(metrics)
        info = mlflow.onnx.log_model(
            onnx_model, name="model", registered_model_name=MODEL_NAME
        )
    version = info.registered_model_version
    # The API reads the threshold from this tag.
    client.set_model_version_tag(
        MODEL_NAME, version, "threshold", f"{best['threshold']:.4f}"
    )

    promoted = metrics["test_pr_auc"] > previous + 0.001  # ignore rounding noise
    if promoted:
        client.set_registered_model_alias(MODEL_NAME, "champion", version)

    # The champion, new or old, was just checked on this data. From now on the
    # drift check compares the requests with it.
    champion = client.get_model_version_by_alias(MODEL_NAME, "champion")
    client.log_dict(champion.run_id, drift_reference(train), "reference.json")

    summary = {
        "best_model": best["name"],
        "params": best["params"],
        "threshold": best["threshold"],
        "model_version": int(version),
        "promoted": promoted,
        "champion_test_pr_auc": previous,
        **metrics,
    }
    with open("metrics.json", "w") as file:
        json.dump(summary, file, indent=2)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
