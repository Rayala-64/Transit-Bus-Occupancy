"""Loads the trained occupancy model and predicts with it. Used by the training script (to measure the
saved file) and, in a later milestone, by the Spark job, so both use exactly the same prediction path.

A model is two files that belong together:
    lgbm_occupancy_v1.txt    the LightGBM trees
    lgbm_occupancy_v1.json   which features in which order, what the model predicts, and how well it did
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import lightgbm as lgb
import numpy as np

from ml.features import FEATURE_COLUMNS

MODEL_VERSION = "lgbm_occupancy_v1"
DEFAULT_MODEL_PATH = Path(__file__).resolve().parent / "models" / f"{MODEL_VERSION}.txt"
CURRENT_PCT_COLUMN = FEATURE_COLUMNS.index("current_occupancy_pct")


class TargetMode(StrEnum):
    OCCUPANCY = "occupancy"  # the model outputs the next stop's occupancy % directly
    DELTA = "delta"  # the model outputs the CHANGE; the current occupancy % is added back


@dataclass(frozen=True)
class OccupancyModel:
    booster: lgb.Booster
    target_mode: TargetMode
    version: str
    metadata: dict

    @classmethod
    def load(cls, model_path: str | Path = DEFAULT_MODEL_PATH) -> OccupancyModel:
        path = Path(model_path)
        metadata = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
        if tuple(metadata["feature_columns"]) != FEATURE_COLUMNS:
            raise ValueError(
                "this model was trained on different features than ml/features.py now produces "
                f"({metadata['feature_columns']} vs {list(FEATURE_COLUMNS)}). Retrain it."
            )
        return cls(lgb.Booster(model_file=str(path)), TargetMode(metadata["target_mode"]), metadata["version"], metadata)

    def predict(self, vectors: Sequence[Sequence[float]]) -> list[float]:
        """Predicted next-stop occupancy % for feature vectors (FeatureRow.vector()), clipped to 0..100."""
        matrix = np.asarray(vectors, dtype=float).reshape(-1, len(FEATURE_COLUMNS))
        raw = self.booster.predict(matrix)
        if self.target_mode is TargetMode.DELTA:
            raw = raw + matrix[:, CURRENT_PCT_COLUMN]
        return np.clip(raw, 0.0, 100.0).tolist()
