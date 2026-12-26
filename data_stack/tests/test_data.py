"""Tests for data generation and cleaning on small tables."""
import pandas as pd
import pytest
from clean_data import clean
from generate_data import generate

GOOD = {
    "timestamp": "2026-01-01 21:30:00", "region": " Cairo ", "operator": "operator_a",
    "latency_ms": 80.0, "throughput_mbps": 5.0, "dropped": 0,
}


def test_removes_duplicates():
    assert len(clean(pd.DataFrame([GOOD, GOOD]))) == 1


def test_normalizes_names_and_adds_hour():
    row = clean(pd.DataFrame([GOOD])).iloc[0]
    assert row["region"] == "cairo"
    assert row["hour"] == 21


def test_impossible_values_become_missing():
    bad = {**GOOD, "latency_ms": -5.0, "throughput_mbps": -1.0}
    row = clean(pd.DataFrame([bad])).iloc[0]
    assert pd.isna(row["latency_ms"])
    assert pd.isna(row["throughput_mbps"])


def test_drops_rows_without_a_valid_label():
    assert clean(pd.DataFrame([{**GOOD, "dropped": 5}])).empty


def test_missing_column_fails():
    with pytest.raises(ValueError, match="region"):
        clean(pd.DataFrame([GOOD]).drop(columns="region"))


def test_generated_drop_rate():
    df = generate(20_000, "none", seed=1, drop_rate=0.08)
    assert df["dropped"].mean() == pytest.approx(0.08, abs=0.01)
