"""Network Quality Insights API."""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from app.model import DropModel
from app.store import PredictionStore
from app.telemetry import PREDICTIONS, setup_telemetry, tracer

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class Session(BaseModel):
    region: str = Field(min_length=1, max_length=50, examples=["canal"])
    operator: str = Field(min_length=1, max_length=50, examples=["operator_a"])
    latency_ms: float = Field(gt=0, le=60_000, examples=[280])
    throughput_mbps: float = Field(ge=0, le=100_000, examples=[1.2])
    hour: int = Field(ge=0, le=23, examples=[21])


class Prediction(BaseModel):
    drop_probability: float
    dropped: bool
    threshold: float
    model_version: str


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The app does not start without a model, so Kubernetes never sends it traffic.
    app.state.model = DropModel.from_registry()
    app.state.store = PredictionStore(os.environ["DATABASE_URL"])
    yield
    app.state.store.close()


app = FastAPI(title="Network Quality Insights", lifespan=lifespan)
setup_telemetry(app)


@app.post("/predict")
def predict(session: Session) -> Prediction:
    # Same normalization as clean_data.py
    row = session.model_dump()
    row["region"] = row["region"].strip().lower()
    row["operator"] = row["operator"].strip().lower()

    model = app.state.model
    with tracer.start_as_current_span("model.predict") as span:
        probability = model.predict(row)
        span.set_attribute("model.version", model.version)
        span.set_attribute("drop.probability", probability)
    result = Prediction(
        drop_probability=round(probability, 4),
        dropped=probability >= model.threshold,
        threshold=model.threshold,
        model_version=model.version,
    )
    PREDICTIONS.labels("drop" if result.dropped else "ok", model.version).inc()
    try:
        with tracer.start_as_current_span("database.save"):
            app.state.store.save({**row, **result.model_dump()})
    except Exception:
        # A database problem must not stop predictions.
        logger.exception("Could not save the prediction")
    return result


@app.get("/stats")
def stats() -> dict:
    try:
        return app.state.store.stats()
    except Exception as error:
        logger.exception("Could not read the statistics")
        raise HTTPException(503, "Statistics are not available") from error


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "model_version": app.state.model.version}
