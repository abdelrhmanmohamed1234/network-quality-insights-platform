"""Clean raw session records.

Usage:
    python clean_data.py --input sessions.csv --output clean_sessions.csv
"""
import argparse

import numpy as np
import pandas as pd

REQUIRED = ["timestamp", "region", "operator", "latency_ms", "throughput_mbps", "dropped"]


def clean(df: pd.DataFrame) -> pd.DataFrame:
    missing_columns = set(REQUIRED) - set(df.columns)
    if missing_columns:
        raise ValueError(f"Missing columns: {sorted(missing_columns)}")

    df = df.drop_duplicates().copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df = df.dropna(subset=["timestamp", "region", "operator"])
    df = df[df["dropped"].isin([0, 1])].copy()

    for column in ["region", "operator"]:
        df[column] = df[column].str.strip().str.lower()

    # Impossible values become missing. Imputation happens in the training
    # pipeline, fitted on the training set only, to avoid data leakage.
    df.loc[df["latency_ms"] <= 0, "latency_ms"] = np.nan
    df.loc[df["throughput_mbps"] < 0, "throughput_mbps"] = np.nan

    df["hour"] = df["timestamp"].dt.hour
    return df.sort_values("timestamp").reset_index(drop=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default="sessions.csv")
    parser.add_argument("--output", default="clean_sessions.csv")
    args = parser.parse_args()

    raw = pd.read_csv(args.input)
    df = clean(raw)
    df.to_csv(args.output, index=False)

    print(f"rows: {len(raw)} -> {len(df)}")
    print(df[["latency_ms", "throughput_mbps"]].isna().sum().to_string())
    print(f"drop_rate: {df['dropped'].mean():.3f}")


if __name__ == "__main__":
    main()
