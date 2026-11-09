"""Trains the next-stop occupancy model and compares it with two simple baselines (Phase 3 PRD 3.3, C14, TC-S03).

Split (chronological, never shuffled): the last day is TEST, the day before is VALIDATION, the rest is TRAIN.
  * TRAIN fits the model.      * VALIDATION stops the training early and chooses between model variants.
  * TEST is looked at once, at the end, for the report.

Two variants are tried and the one with the lower VALIDATION error is saved:
  occupancy  the model outputs the next stop's occupancy %.
  delta      the model outputs the CHANGE from the current occupancy %, which is then added back.
Trees predict flat steps, so "same as now" is hard for them to copy exactly; predicting the change is easier.

Baselines:
  persistence  next stop = current occupancy %                    (the PRD baseline)
  profile      current % + the average change seen in training at the same (route, direction, stop, hour)

Usage:  python -m ml.train_lightgbm [--data data/ml/training_examples.csv]
Exit code 0 if the saved model beats persistence on the test day for BOTH MAE and RMSE, else 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from ml.features import FEATURE_COLUMNS
from ml.model import DEFAULT_MODEL_PATH, MODEL_VERSION, OccupancyModel, TargetMode
from simulator.models.config import load_config

DEFAULT_DATA = Path("data/ml/training_examples.csv")
DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "sim_config.yaml"
TARGET = "target_occupancy_pct"
CURRENT = "current_occupancy_pct"
PROFILE_KEY = ["route_id", "direction_id", "stop_sequence", "hour_of_day"]
EARLY_STOPPING_ROUNDS = 30  # PRD 3.3
MAX_ROUNDS = 2000
LGB_PARAMS = {
    "objective": "regression", "learning_rate": 0.05, "num_leaves": 31, "min_data_in_leaf": 50,
    "verbosity": -1, "deterministic": True, "force_row_wise": True, "num_threads": 1,
}


@dataclass(frozen=True)
class Split:
    train: pd.DataFrame
    validation: pd.DataFrame
    test: pd.DataFrame


def chronological_split(frame: pd.DataFrame) -> Split:
    """Last day = test, day before = validation, earlier days = train. Needs at least 3 days."""
    days = sorted(frame["day"].unique())
    if len(days) < 3:
        raise ValueError(f"need at least 3 simulated days (train, validation, test), found {len(days)}")
    split = Split(
        train=frame[frame["day"] < days[-2]], validation=frame[frame["day"] == days[-2]], test=frame[frame["day"] == days[-1]]
    )
    # The rule that prevents leakage from the future: every training row is earlier than every validation row, and so on.
    assert split.train["event_timestamp"].max() < split.validation["event_timestamp"].min()
    assert split.validation["event_timestamp"].max() < split.test["event_timestamp"].min()
    return split


def metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    error = predicted - actual
    total = float(((actual - actual.mean()) ** 2).sum())
    return {
        "mae": float(np.abs(error).mean()),
        "rmse": float(np.sqrt((error**2).mean())),
        "r2": float(1 - (error**2).sum() / total) if total > 0 else float("nan"),
    }


def persistence_predict(frame: pd.DataFrame) -> np.ndarray:
    return frame[CURRENT].to_numpy()


class ProfileBaseline:
    """current % + the average training-set change at the same (route, direction, stop, hour). Unseen keys: no change."""

    def fit(self, train: pd.DataFrame) -> ProfileBaseline:
        change = (train[TARGET] - train[CURRENT]).rename("change")
        self._average = change.groupby([train[c] for c in PROFILE_KEY]).mean()
        return self

    def predict(self, frame: pd.DataFrame) -> np.ndarray:
        keys = pd.MultiIndex.from_frame(frame[PROFILE_KEY])
        change = self._average.reindex(keys).fillna(0.0).to_numpy()
        return np.clip(frame[CURRENT].to_numpy() + change, 0.0, 100.0)


def train_booster(split: Split, mode: TargetMode, seed: int) -> lgb.Booster:
    def labels(frame: pd.DataFrame) -> np.ndarray:
        return (frame[TARGET] - frame[CURRENT]).to_numpy() if mode is TargetMode.DELTA else frame[TARGET].to_numpy()

    columns = list(FEATURE_COLUMNS)
    train_set = lgb.Dataset(split.train[columns].to_numpy(), label=labels(split.train), feature_name=columns)
    valid_set = lgb.Dataset(split.validation[columns].to_numpy(), label=labels(split.validation), reference=train_set)
    return lgb.train(
        {**LGB_PARAMS, "seed": seed}, train_set, num_boost_round=MAX_ROUNDS, valid_sets=[valid_set],
        callbacks=[lgb.early_stopping(EARLY_STOPPING_ROUNDS, verbose=False)],
    )


def save_model(booster: lgb.Booster, mode: TargetMode, path: Path, metadata: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    booster.save_model(str(path), num_iteration=booster.best_iteration)
    path.with_suffix(".json").write_text(
        json.dumps({**metadata, "target_mode": mode.value}, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def evaluate_saved(path: Path, frame: pd.DataFrame) -> np.ndarray:
    """Predictions from the SAVED files through the production prediction path (ml.model)."""
    model = OccupancyModel.load(path)
    return np.asarray(model.predict(frame[list(FEATURE_COLUMNS)].to_numpy()))


def run(data_path: Path, model_path: Path, seed: int) -> tuple[dict, bool]:
    frame = pd.read_csv(data_path, encoding="utf-8", dtype={"route_id": str})
    split = chronological_split(frame)
    profile = ProfileBaseline().fit(split.train)

    # Train both variants and keep the one with the lower VALIDATION MAE (the test day is not used to choose).
    candidates = {}
    for mode in TargetMode:
        booster = train_booster(split, mode, seed)
        save_model(booster, mode, model_path, {"version": MODEL_VERSION, "feature_columns": list(FEATURE_COLUMNS)})
        candidates[mode] = {
            "booster": booster, "validation": metrics(split.validation[TARGET].to_numpy(), evaluate_saved(model_path, split.validation)),
        }
    chosen = min(candidates, key=lambda m: candidates[m]["validation"]["mae"])
    booster = candidates[chosen]["booster"]

    results: dict[str, dict] = {}
    for name, part in (("validation", split.validation), ("test", split.test)):
        actual = part[TARGET].to_numpy()
        results[name] = {
            "persistence": metrics(actual, persistence_predict(part)),
            "profile_baseline": metrics(actual, profile.predict(part)),
        }
    importance = dict(zip(FEATURE_COLUMNS, booster.feature_importance("gain").round(1).tolist()))
    metadata = {
        "version": MODEL_VERSION, "feature_columns": list(FEATURE_COLUMNS), "lightgbm_version": lgb.__version__, "seed": seed,
        "params": LGB_PARAMS, "best_iteration": booster.best_iteration, "data_sha256": hashlib.sha256(data_path.read_bytes()).hexdigest(),
        "rows": {"train": len(split.train), "validation": len(split.validation), "test": len(split.test)},
        "days": {"train": sorted(split.train["day"].unique().tolist()), "validation": int(split.validation["day"].iloc[0]), "test": int(split.test["day"].iloc[0])},
        "validation_mae_by_variant": {m.value: c["validation"]["mae"] for m, c in candidates.items()},
        "feature_importance_gain": importance,
    }
    save_model(booster, chosen, model_path, metadata)  # rewrite the chosen variant's files with full metadata

    for name, part in (("validation", split.validation), ("test", split.test)):
        results[name]["lightgbm"] = metrics(part[TARGET].to_numpy(), evaluate_saved(model_path, part))
    beats = {k: results["test"]["lightgbm"][k] < results["test"]["persistence"][k] for k in ("mae", "rmse")}
    metadata.update({"target_mode": chosen.value, "metrics": results, "acceptance_tc_s03": {"beats_persistence_on_test": beats}})
    model_path.with_suffix(".json").write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return metadata, all(beats.values())


def format_report(metadata: dict) -> str:
    lines = [f"Chosen variant: {metadata['target_mode']} (validation MAE by variant: {metadata['validation_mae_by_variant']})",
             f"Rows: {metadata['rows']}   days: {metadata['days']}", ""]
    for part in ("validation", "test"):
        lines += [f"{part.upper()} day", f"  {'model':<18}{'MAE':>8}{'RMSE':>8}{'R2':>8}"]
        for name in ("persistence", "profile_baseline", "lightgbm"):
            m = metadata["metrics"][part][name]
            lines.append(f"  {name:<18}{m['mae']:>8.3f}{m['rmse']:>8.3f}{m['r2']:>8.4f}")
        lines.append("")
    lines.append("Feature importance (gain): " + ", ".join(f"{k}={v:g}" for k, v in sorted(metadata["feature_importance_gain"].items(), key=lambda kv: -kv[1])))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train and evaluate the next-stop occupancy model.")
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    if not args.data.exists():
        print(f"FAIL: {args.data} not found. Create it first: python -m ml.generate_training_data")
        return 1

    metadata, passed = run(args.data, args.model, load_config(args.config).simulation.seed)
    print(format_report(metadata))
    test = metadata["metrics"]["test"]
    print(f"\nTC-S03 {'PASS' if passed else 'FAIL'}: test MAE {test['lightgbm']['mae']:.3f} vs persistence {test['persistence']['mae']:.3f}; "
          f"RMSE {test['lightgbm']['rmse']:.3f} vs {test['persistence']['rmse']:.3f}. Model saved to {args.model}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
