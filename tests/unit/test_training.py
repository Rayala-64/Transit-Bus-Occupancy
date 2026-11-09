"""Training helpers, the model wrapper, and the training-table writer. Small synthetic data, no simulator run."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest

from ml.features import FEATURE_COLUMNS, StopVisit, training_examples
from ml.generate_training_data import CSV_COLUMNS, day_index, write_examples
from ml.model import OccupancyModel, TargetMode
from ml.train_lightgbm import (
    CURRENT,
    TARGET,
    ProfileBaseline,
    chronological_split,
    metrics,
    persistence_predict,
)

T0 = datetime(2026, 11, 2, 8, 0, tzinfo=UTC)


def table(days=5, per_day=4):
    rows = []
    for day in range(days):
        for i in range(per_day):
            rows.append({
                "day": day, "event_timestamp": (T0 + timedelta(days=day, minutes=i)).isoformat(), "route_id": "1097",
                "direction_id": 0, "stop_sequence": 1 + i % 2, "hour_of_day": 8, CURRENT: 10.0 * (i + 1), TARGET: 10.0 * (i + 1) + 5,
            })
    return pd.DataFrame(rows)


# --- chronological split ---


def test_split_uses_the_last_day_for_test_and_the_one_before_for_validation():
    split = chronological_split(table(days=5))
    assert sorted(split.train["day"].unique()) == [0, 1, 2]
    assert list(split.validation["day"].unique()) == [3] and list(split.test["day"].unique()) == [4]


def test_split_needs_at_least_three_days():
    with pytest.raises(ValueError, match="at least 3"):
        chronological_split(table(days=2))


def test_split_refuses_data_whose_days_overlap_in_time():
    frame = table(days=4)
    frame.loc[frame["day"] == 0, "event_timestamp"] = (T0 + timedelta(days=30)).isoformat()  # "day 0" happens last
    with pytest.raises(AssertionError):
        chronological_split(frame)


# --- metrics and baselines ---


def test_metrics_on_a_known_example():
    result = metrics(np.array([10.0, 20.0, 30.0]), np.array([12.0, 18.0, 30.0]))
    assert result["mae"] == pytest.approx(4 / 3) and result["rmse"] == pytest.approx(np.sqrt(8 / 3))
    assert result["r2"] == pytest.approx(1 - 8 / 200)


def test_perfect_predictions_have_zero_error_and_r2_of_one():
    result = metrics(np.array([1.0, 2.0, 5.0]), np.array([1.0, 2.0, 5.0]))
    assert result == {"mae": 0.0, "rmse": 0.0, "r2": 1.0}


def test_persistence_predicts_the_current_occupancy():
    frame = table()
    assert list(persistence_predict(frame)) == list(frame[CURRENT])


def test_profile_baseline_adds_the_average_training_change_and_clips():
    train = pd.DataFrame({"route_id": ["1"] * 3, "direction_id": [0] * 3, "stop_sequence": [4] * 3, "hour_of_day": [8] * 3,
                          CURRENT: [10.0, 20.0, 30.0], TARGET: [14.0, 26.0, 33.0]})  # changes 4, 6, 3 -> mean 13/3
    baseline = ProfileBaseline().fit(train)
    probe = pd.DataFrame({"route_id": ["1", "1", "1"], "direction_id": [0, 0, 0], "stop_sequence": [4, 9, 4],
                          "hour_of_day": [8, 8, 8], CURRENT: [50.0, 50.0, 98.0]})
    assert baseline.predict(probe) == pytest.approx([50 + 13 / 3, 50.0, 100.0])  # unseen stop: no change; clipped at 100


# --- model wrapper ---


def fake_model(tmp_path, mode, columns=None):
    rng = np.random.default_rng(0)
    x = rng.uniform(0, 100, size=(300, len(FEATURE_COLUMNS)))
    y = np.full(300, 5.0) if mode is TargetMode.DELTA else x[:, 0] + 5
    booster = lgb.train({"objective": "regression", "verbosity": -1, "min_data_in_leaf": 5}, lgb.Dataset(x, label=y), 30)
    path = tmp_path / "m.txt"
    booster.save_model(str(path))
    path.with_suffix(".json").write_text(json.dumps({
        "version": "t", "feature_columns": list(columns or FEATURE_COLUMNS), "target_mode": mode.value}), encoding="utf-8")
    return path


def test_delta_model_adds_the_current_occupancy_back(tmp_path):
    model = OccupancyModel.load(fake_model(tmp_path, TargetMode.DELTA))
    vector = [40.0] + [10.0] * (len(FEATURE_COLUMNS) - 1)
    assert model.predict([vector])[0] == pytest.approx(45.0, abs=0.5)


def test_predictions_are_clipped_to_0_100(tmp_path):
    model = OccupancyModel.load(fake_model(tmp_path, TargetMode.DELTA))
    high, low = [99.0] + [10.0] * 7, [0.0] + [10.0] * 7
    assert 0.0 <= model.predict([low])[0] and model.predict([high])[0] == 100.0


def test_a_model_trained_on_other_features_is_rejected(tmp_path):
    path = fake_model(tmp_path, TargetMode.OCCUPANCY, columns=[*FEATURE_COLUMNS[:-1], "something_else"])
    with pytest.raises(ValueError, match="different features"):
        OccupancyModel.load(path)


# --- the training table ---


def make_examples():
    visits = [StopVisit(f"evt_pax_{s:016x}", T0 + timedelta(days=d, minutes=2 * s), "BMTC_R1_01", "1097", 0, f"S{s}", s, 3, 1,
                        10 + s, 60) for d in (0, 1) for s in range(1, 8)]
    return training_examples(visits, {("1097", 0): 46})


def test_table_columns_and_values(tmp_path):
    examples = make_examples()
    write_examples(examples, T0, tmp_path / "t.csv")
    frame = pd.read_csv(tmp_path / "t.csv")
    assert list(frame.columns) == list(CSV_COLUMNS) and len(frame) == len(examples)
    assert set(frame["day"]) == {0, 1}
    assert frame["headway_sec"].isna().all()  # a single bus: no earlier bus, so the cell is empty
    assert frame[TARGET].iloc[0] == pytest.approx(examples[0].target_occupancy_pct)


def test_the_table_file_is_identical_when_written_twice(tmp_path):
    write_examples(make_examples(), T0, tmp_path / "a.csv")
    write_examples(make_examples(), T0, tmp_path / "b.csv")
    assert (tmp_path / "a.csv").read_bytes() == (tmp_path / "b.csv").read_bytes()


def test_day_index_counts_24_hour_blocks_from_the_run_start():
    examples = make_examples()
    assert {day_index(e, T0) for e in examples} == {0, 1}
