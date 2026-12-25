"""Generate synthetic network session records.

Usage:
    python generate_data.py                    # baseline data
    python generate_data.py --drift data       # input distribution changes
    python generate_data.py --drift concept    # input/label relationship changes
"""
import argparse
from math import erf

import numpy as np
import pandas as pd

# Empirical quantiles from NordicDat (zenodo.org/records/10964584, CC BY 4.0),
# rows with service available. Throughput is downlink / 1000 (Mbps as in the paper).
PROBS = [0, 0.01, 0.05, 0.1, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99, 0.999]
LATENCY_Q = [23.3, 30.4, 33.8, 37.1, 48.4, 85.9, 127.0, 230.0, 382.8, 1031.0, 2860.7]
THROUGHPUT_Q = [0.001, 0.018, 0.041, 0.086, 0.956, 5.219, 12.148, 22.405, 25.096, 28.77, 43.679]
LATENCY_THROUGHPUT_CORR = -0.226
MEDIAN_LATENCY, MEDIAN_THROUGHPUT = LATENCY_Q[5], THROUGHPUT_Q[5]

REGIONS = {"cairo": 0.0, "alexandria": 0.1, "delta": 0.3, "canal": 0.2, "upper_egypt": 0.6}
OPERATORS = {"operator_a": 0.0, "operator_b": 0.25, "operator_c": 0.5}


def sigmoid(x: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-x))


def calibrate(score: np.ndarray, target: float) -> float:
    """Find the intercept that gives the target drop rate (bisection)."""
    low, high = -20.0, 20.0
    for _ in range(60):
        mid = (low + high) / 2
        low, high = (mid, high) if sigmoid(score + mid).mean() < target else (low, mid)
    return mid


def generate(rows: int, drift: str, seed: int, drop_rate: float,
             intercept: float | None = None) -> pd.DataFrame:
    rng = np.random.default_rng(seed)

    start = pd.Timestamp("2026-01-01" if drift == "none" else "2026-07-01")
    seconds = np.sort(rng.integers(0, 180 * 24 * 3600, rows))
    timestamp = start + pd.to_timedelta(seconds, unit="s")

    region = rng.choice(list(REGIONS), rows, p=[0.35, 0.20, 0.20, 0.10, 0.15])
    operator = rng.choice(list(OPERATORS), rows, p=[0.45, 0.35, 0.20])
    peak = timestamp.hour.isin(range(19, 24)).astype(float)

    # Correlated uniforms (Gaussian copula) mapped to the real distributions.
    corr = LATENCY_THROUGHPUT_CORR
    z = rng.multivariate_normal([0, 0], [[1, corr], [corr, 1]], rows)
    u = 0.5 * (1 + np.vectorize(erf)(z / np.sqrt(2)))
    latency = np.interp(u[:, 0], PROBS, LATENCY_Q) * (1 + 0.3 * peak)
    throughput = np.interp(u[:, 1], PROBS, THROUGHPUT_Q) * (1 - 0.2 * peak)
    if drift == "data":
        latency *= 1.6
        throughput *= 0.7

    # Ground truth rule: this is what the model has to learn.
    latency_weight, throughput_weight = 1.3, -0.9
    if drift == "concept":
        latency_weight, throughput_weight = 0.4, -1.8

    score = (
        latency_weight * np.log(latency / MEDIAN_LATENCY)
        + throughput_weight * np.log((throughput + 0.1) / (MEDIAN_THROUGHPUT + 0.1))
        + pd.Series(region).map(REGIONS).to_numpy()
        + pd.Series(operator).map(OPERATORS).to_numpy()
        + 0.4 * peak
    )
    if intercept is None:
        intercept = calibrate(score, drop_rate)
    dropped = rng.binomial(1, sigmoid(score + intercept))

    frame = pd.DataFrame({
        "timestamp": timestamp,
        "region": region,
        "operator": operator,
        "latency_ms": latency.round(1),
        "throughput_mbps": throughput.round(2),
        "dropped": dropped,
    })
    frame.attrs["intercept"] = intercept
    return frame


def add_noise(df: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Add dirty records so the cleaning step has real work to do."""
    rng = np.random.default_rng(seed + 1)
    missing = rng.choice(df.index, int(len(df) * 0.01), replace=False)
    df.loc[missing, "latency_ms"] = np.nan
    invalid = rng.choice(df.index, int(len(df) * 0.005), replace=False)
    df.loc[invalid, "throughput_mbps"] = -1.0
    duplicates = df.sample(frac=0.01, random_state=seed)
    return pd.concat([df, duplicates]).sort_values("timestamp").reset_index(drop=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=50_000)
    parser.add_argument("--drift", choices=["none", "data", "concept"], default="none")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--drop-rate", type=float, default=0.08)
    parser.add_argument("--output", default="sessions.csv")
    args = parser.parse_args()

    baseline = generate(args.rows, "none", args.seed, args.drop_rate)
    if args.drift != "none":
        baseline = generate(args.rows, args.drift, args.seed, args.drop_rate,
                            intercept=baseline.attrs["intercept"])
    df = add_noise(baseline, args.seed)
    df.to_csv(args.output, index=False)
    print(f"rows={len(df)} drop_rate={df['dropped'].mean():.3f} file={args.output}")


if __name__ == "__main__":
    main()
