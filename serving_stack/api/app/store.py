"""Save predictions in Postgres so /stats is the same on every replica."""
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS predictions (
    id BIGSERIAL PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    region TEXT NOT NULL,
    operator TEXT NOT NULL,
    latency_ms REAL NOT NULL,
    throughput_mbps REAL NOT NULL,
    hour SMALLINT NOT NULL,
    drop_probability REAL NOT NULL,
    dropped BOOLEAN NOT NULL,
    model_version TEXT NOT NULL
)
"""

INSERT = """
INSERT INTO predictions (region, operator, latency_ms, throughput_mbps, hour,
                         drop_probability, dropped, model_version)
VALUES (%(region)s, %(operator)s, %(latency_ms)s, %(throughput_mbps)s, %(hour)s,
        %(drop_probability)s, %(dropped)s, %(model_version)s)
"""

SUMMARY = """
SELECT count(*) AS predictions,
       count(*) FILTER (WHERE dropped) AS predicted_drops,
       coalesce(avg(drop_probability), 0)::float AS avg_drop_probability
FROM predictions
"""

BY_REGION = """
SELECT region, count(*) AS predictions,
       count(*) FILTER (WHERE dropped) AS predicted_drops
FROM predictions GROUP BY region ORDER BY region
"""


class PredictionStore:
    def __init__(self, url: str):
        self.pool = ConnectionPool(
            url, min_size=1, max_size=5, timeout=3, open=True,
            kwargs={"row_factory": dict_row},
        )
        self.pool.wait(timeout=30)
        with self.pool.connection() as connection:
            # The lock stops two replicas from creating the table together.
            connection.execute("SELECT pg_advisory_xact_lock(1)")
            connection.execute(CREATE_TABLE)

    def save(self, row: dict) -> None:
        with self.pool.connection() as connection:
            connection.execute(INSERT, row)

    def stats(self) -> dict:
        with self.pool.connection() as connection:
            summary = connection.execute(SUMMARY).fetchone()
            summary["by_region"] = connection.execute(BY_REGION).fetchall()
        return summary

    def close(self) -> None:
        self.pool.close()
