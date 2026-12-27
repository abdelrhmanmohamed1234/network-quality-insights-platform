import numpy as np
import pytest

from app.drift import psi

EDGES = [10, 20, 30]
NUMBERS = {"edges": EDGES, "shares": [0.25, 0.25, 0.25, 0.25]}
NAMES = {"categories": ["a", "b"], "shares": [0.5, 0.5, 0.0]}


def test_same_distribution_has_no_drift():
    assert psi([5, 15, 25, 35] * 50, NUMBERS) == pytest.approx(0)
    assert psi(["a", "b"] * 50, NAMES) == pytest.approx(0, abs=1e-3)


def test_moved_numbers_are_drift():
    values = list(np.array([5, 15, 25, 35] * 50) + 15)
    assert psi(values, NUMBERS) > 0.2


def test_new_category_is_drift():
    assert psi(["a", "b", "new"] * 50, NAMES) > 0.2
