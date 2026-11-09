"""The training-table generator on the real routes: same seed -> byte-identical file."""

from __future__ import annotations

import pandas as pd
import pytest

from ml.generate_training_data import CSV_COLUMNS, main

pytestmark = pytest.mark.integration


def test_the_generator_is_reproducible_and_writes_the_expected_table(tmp_path):
    first, second = tmp_path / "a.csv", tmp_path / "b.csv"
    assert main(["--days", "0.2", "--out", str(first)]) == 0
    assert main(["--days", "0.2", "--out", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()

    frame = pd.read_csv(first, dtype={"route_id": str})
    assert list(frame.columns) == list(CSV_COLUMNS) and len(frame) > 500
    assert frame["target_occupancy_pct"].between(0, 100).all()
    assert (frame["stop_sequence"] <= frame["num_stops"] - 2).all()  # the last two stops are never examples
