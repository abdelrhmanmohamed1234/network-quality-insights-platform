"""Metrics for Prometheus and traces for Jaeger."""
import os

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import Counter
from prometheus_fastapi_instrumentator import Instrumentator

PREDICTIONS = Counter(
    "netq_predictions_total", "Predictions by result", ["result", "model_version"]
)
tracer = trace.get_tracer("netq-api")


def setup_telemetry(app: FastAPI) -> None:
    # /metrics: request count, latency and status for every endpoint
    Instrumentator(excluded_handlers=["/health", "/metrics"]).instrument(
        app, latency_lowr_buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5)
    ).expose(app, include_in_schema=False)

    # Traces are sent only when a collector address is set.
    # The service name comes from OTEL_SERVICE_NAME.
    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        provider = TracerProvider()
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(provider)
        FastAPIInstrumentor.instrument_app(
            app, excluded_urls="health,metrics", exclude_spans=["send", "receive"]
        )
