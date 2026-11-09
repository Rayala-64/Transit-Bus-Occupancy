"""TC-S03 on the real, saved model files, plus reproducibility. Skipped (not passed) until the model exists:
    python -m ml.generate_training_data
    python -m ml.train_lightgbm
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ml.features import FEATURE_COLUMNS, FeatureState, StopVisit
from ml.model import DEFAULT_MODEL_PATH, OccupancyModel
from ml.train_lightgbm import DEFAULT_DATA, run

pytestmark = pytest.mark.integration
METADATA = DEFAULT_MODEL_PATH.with_suffix(".json")

needs_model = pytest.mark.skipif(not (DEFAULT_MODEL_PATH.exists() and METADATA.exists()), reason="model not trained yet")
needs_data = pytest.mark.skipif(not Path(DEFAULT_DATA).exists(), reason="training table not generated yet")


@needs_model
def test_tc_s03_the_saved_model_beats_persistence_on_the_test_day():
    test = json.loads(METADATA.read_text(encoding="utf-8"))["metrics"]["test"]
    assert test["lightgbm"]["mae"] < test["persistence"]["mae"]
    assert test["lightgbm"]["rmse"] < test["persistence"]["rmse"]


@needs_model
def test_the_saved_model_also_beats_the_stronger_profile_baseline():
    test = json.loads(METADATA.read_text(encoding="utf-8"))["metrics"]["test"]
    assert test["lightgbm"]["mae"] < test["profile_baseline"]["mae"]


@needs_model
def test_the_saved_model_uses_the_current_feature_list_and_the_test_day_is_the_last_one():
    metadata = json.loads(METADATA.read_text(encoding="utf-8"))
    assert metadata["feature_columns"] == list(FEATURE_COLUMNS)
    assert metadata["days"]["test"] > metadata["days"]["validation"] > max(metadata["days"]["train"])


@needs_model
def test_the_model_predicts_a_sensible_value_for_a_real_stop_visit():
    visit = StopVisit("evt_pax_0123456789abcdef", datetime(2026, 11, 9, 8, 30, tzinfo=UTC), "BMTC_R1_01", "1097", 0, "S5", 5, 6, 1, 30, 60)
    row = FeatureState({("1097", 0): 46}).observe(visit)
    prediction = OccupancyModel.load().predict([row.vector()])[0]
    assert 0 <= prediction <= 100 and abs(prediction - row.current_occupancy_pct) < 25


@needs_data
def test_training_twice_on_the_same_table_gives_the_identical_model(tmp_path):
    first, second = tmp_path / "a" / "m.txt", tmp_path / "b" / "m.txt"
    run(Path(DEFAULT_DATA), first, seed=42)
    run(Path(DEFAULT_DATA), second, seed=42)
    assert hashlib.sha256(first.read_bytes()).hexdigest() == hashlib.sha256(second.read_bytes()).hexdigest()
