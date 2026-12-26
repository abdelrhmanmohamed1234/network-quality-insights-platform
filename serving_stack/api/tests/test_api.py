"""API tests with a fake model and store, so no MLflow or Postgres is needed."""
import pytest
from fastapi.testclient import TestClient

from app import main

SESSION = {
    "region": " Canal ", "operator": "operator_a",
    "latency_ms": 280, "throughput_mbps": 1.2, "hour": 21,
}


class FakeModel:
    version = "7"
    threshold = 0.25

    def predict(self, session):
        return 0.8 if session["latency_ms"] > 200 else 0.1


class FakeStore:
    def __init__(self, url):
        self.rows = []

    def save(self, row):
        self.rows.append(row)

    def stats(self):
        return {"predictions": len(self.rows)}

    def close(self):
        pass


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "fake")
    monkeypatch.setattr(main.DropModel, "from_registry", FakeModel)
    monkeypatch.setattr(main, "PredictionStore", FakeStore)
    with TestClient(main.app) as test_client:
        yield test_client


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "model_version": "7"}


def test_predict_drop(client):
    response = client.post("/predict", json=SESSION)
    assert response.status_code == 200
    assert response.json() == {
        "drop_probability": 0.8, "dropped": True,
        "threshold": 0.25, "model_version": "7",
    }
    assert main.app.state.store.rows[0]["region"] == "canal"


def test_predict_no_drop(client):
    response = client.post("/predict", json={**SESSION, "latency_ms": 40})
    assert response.json()["dropped"] is False


@pytest.mark.parametrize(
    "field, value", [("latency_ms", 0), ("throughput_mbps", -1), ("hour", 24)]
)
def test_invalid_input(client, field, value):
    assert client.post("/predict", json={**SESSION, field: value}).status_code == 422


def test_predict_works_when_database_fails(client, monkeypatch):
    def broken(row):
        raise ConnectionError

    monkeypatch.setattr(main.app.state.store, "save", broken)
    assert client.post("/predict", json=SESSION).status_code == 200


def test_stats(client):
    client.post("/predict", json=SESSION)
    assert client.get("/stats").json() == {"predictions": 1}


def test_metrics(client):
    client.post("/predict", json=SESSION)
    metrics = client.get("/metrics").text
    assert 'netq_predictions_total{model_version="7",result="drop"}' in metrics
    assert 'handler="/predict"' in metrics
