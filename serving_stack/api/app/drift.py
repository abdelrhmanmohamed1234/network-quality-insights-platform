"""Compare the latest requests with the training data of the champion model.

Runs as a CronJob. PSI (Population Stability Index) measures how much the
distribution of one feature moved: below 0.1 is normal, above 0.2 is drift.
"""
import json
import logging
import os
import sys
import urllib.request

import mlflow
import numpy as np
import psycopg
from mlflow import MlflowClient
from prometheus_client import CollectorRegistry, Gauge, push_to_gateway

from app.model import MODEL_ALIAS, MODEL_NAME

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("drift")

THRESHOLD = float(os.getenv("DRIFT_THRESHOLD", "0.2"))
WINDOW = int(os.getenv("DRIFT_WINDOW", "2000"))
MIN_ROWS = int(os.getenv("DRIFT_MIN_ROWS", "500"))
FEATURES = ["region", "operator", "latency_ms", "throughput_mbps"]


def shares(values: list, reference: dict) -> np.ndarray:
    """Share of the values in each category, or in each bin of the training data."""
    if "categories" in reference:
        counts = [values.count(category) for category in reference["categories"]]
        counts.append(len(values) - sum(counts))  # never seen in training
    else:
        bins = np.searchsorted(reference["edges"], values, side="right")
        counts = np.bincount(bins, minlength=len(reference["edges"]) + 1)
    return np.asarray(counts) / len(values)


def psi(values: list, reference: dict) -> float:
    actual = np.maximum(shares(values, reference), 1e-4)
    expected = np.maximum(reference["shares"], 1e-4)
    return float(np.sum((actual - expected) * np.log(actual / expected)))


def load_reference() -> tuple[str, dict]:
    champion = MlflowClient().get_model_version_by_alias(MODEL_NAME, MODEL_ALIAS)
    reference = mlflow.artifacts.load_dict(f"runs:/{champion.run_id}/reference.json")
    return str(champion.version), reference


def load_requests() -> dict:
    query = f"SELECT {', '.join(FEATURES)} FROM predictions ORDER BY id DESC LIMIT %s"
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        rows = connection.execute(query, [WINDOW]).fetchall()
    return {name: [row[i] for row in rows] for i, name in enumerate(FEATURES)}


def push_metrics(scores: dict, version: str) -> None:
    address = os.getenv("PUSHGATEWAY_ADDRESS")
    if not address:
        return
    registry = CollectorRegistry()
    gauge = Gauge("netq_feature_psi", "Drift of each input feature",
                  ["feature", "model_version"], registry=registry)
    for feature, score in scores.items():
        gauge.labels(feature, version).set(score)
    push_to_gateway(address, job="drift-check", registry=registry)


def start_retraining() -> None:
    """Start the training workflow in GitHub Actions."""
    token, repository = os.getenv("GITHUB_TOKEN"), os.getenv("GITHUB_REPOSITORY")
    if not token or not repository:
        logger.info("No GitHub token, retraining must be started by hand")
        return
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repository}/actions/workflows/train.yml/dispatches",
        data=json.dumps({"ref": "main", "inputs": {"drift": "data"}}).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        logger.info("Retraining started, GitHub answered %s", response.status)


def main() -> None:
    requests = load_requests()
    rows = len(requests["region"])
    if rows < MIN_ROWS:
        logger.info("Only %s requests, need %s. Nothing to check.", rows, MIN_ROWS)
        return

    version, reference = load_reference()
    scores = {name: psi(requests[name], reference[name]) for name in FEATURES}
    for name, score in scores.items():
        logger.info("%-16s psi=%.3f %s", name, score, "DRIFT" if score > THRESHOLD else "ok")
    push_metrics(scores, version)

    if max(scores.values()) > THRESHOLD:
        logger.warning("Data drift found in the last %s requests", rows)
        start_retraining()
    else:
        logger.info("No drift in the last %s requests", rows)


if __name__ == "__main__":
    sys.exit(main())
