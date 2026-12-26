"""Load the champion model from the MLflow registry and run it with ONNX Runtime."""
import logging
import os
from pathlib import Path

import numpy as np
import onnxruntime as ort

import mlflow
from mlflow import MlflowClient

logger = logging.getLogger(__name__)
MODEL_NAME = os.getenv("MODEL_NAME", "netq-drop")
MODEL_ALIAS = os.getenv("MODEL_ALIAS", "champion")


class DropModel:
    def __init__(self, path: str, version: str, threshold: float):
        self.session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
        self.version = version
        self.threshold = threshold

    @classmethod
    def from_registry(cls) -> "DropModel":
        # The tracking server address comes from MLFLOW_TRACKING_URI.
        champion = MlflowClient().get_model_version_by_alias(MODEL_NAME, MODEL_ALIAS)
        folder = mlflow.artifacts.download_artifacts(
            f"models:/{MODEL_NAME}/{champion.version}"
        )
        threshold = float(champion.tags.get("threshold", 0.5))
        logger.info("Loaded %s version %s", MODEL_NAME, champion.version)
        return cls(str(Path(folder) / "model.onnx"), str(champion.version), threshold)

    def predict(self, session: dict) -> float:
        """Return the probability that the session drops."""
        feed = {
            "region": np.array([[session["region"]]], dtype=object),
            "operator": np.array([[session["operator"]]], dtype=object),
            "latency_ms": np.array([[session["latency_ms"]]], dtype=np.float32),
            "throughput_mbps": np.array([[session["throughput_mbps"]]], dtype=np.float32),
            "hour": np.array([[session["hour"]]], dtype=np.float32),
        }
        return float(self.session.run(None, feed)[1][0, 1])
