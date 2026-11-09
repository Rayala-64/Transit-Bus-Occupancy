"""Builds the training table by running the simulator fast-forward (Phase 3 PRD 3.3 and amendment C13).

No Kafka and no Spark: the simulator runs in memory and every PASSENGER_FLOW event goes through the same
feature code (ml/features.py) that the streaming job will use. Same seed -> byte-identical file.

One row = one bus leaving one stop. Columns: day, event_timestamp, vehicle_id, route_id, direction_id,
num_stops, the 8 features, and target_occupancy_pct (the same bus's occupancy % after the NEXT stop).
`day` counts 24-hour blocks from the start of the run (0, 1, 2, ...), and the training script splits on it.

Usage:  python -m ml.generate_training_data [--days 7] [--out data/ml/training_examples.csv]
"""

from __future__ import annotations

import argparse
import csv
import logging
import sys
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

from ml.features import FEATURE_COLUMNS, StopVisit, TrainingExample, load_leg_lengths, training_examples
from simulator.controller import SimulationController
from simulator.models.config import SimConfig, load_config

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "sim_config.yaml"
DEFAULT_OUT = Path("data/ml/training_examples.csv")
# Fixed, so the file does not depend on when you run it. The simulator has no weekday effect.
DEFAULT_START_DATE = date(2026, 11, 2)
SECONDS_PER_DAY = 86_400
ID_COLUMNS = ("day", "event_timestamp", "vehicle_id", "route_id", "direction_id", "num_stops")
CSV_COLUMNS = (*ID_COLUMNS, *FEATURE_COLUMNS, "target_occupancy_pct")

logger = logging.getLogger(__name__)


def simulate_visits(config: SimConfig, days: float, start_date: date) -> tuple[list[StopVisit], datetime]:
    """Run the fleet for `days` simulated days. Returns the passenger visits and the run's start time."""
    config = config.model_copy(update={"defects": config.defects.model_copy(update={"enabled": False})})
    visits: list[StopVisit] = []

    def keep_passenger_events(event) -> None:  # telemetry is not needed here, so it is not stored
        if event.event_type == "PASSENGER_FLOW":
            visits.append(StopVisit.from_mapping(event.model_dump()))

    controller = SimulationController(config, keep_passenger_events, sim_date=start_date, pace=False)
    run_start = datetime.combine(start_date, config.simulation.start_time, UTC)
    controller.start(max_ticks=round(days * SECONDS_PER_DAY / config.simulation.tick_seconds))
    return visits, run_start


def day_index(example: TrainingExample, run_start: datetime) -> int:
    return int((example.features.event_timestamp - run_start).total_seconds() // SECONDS_PER_DAY)


def write_examples(examples: list[TrainingExample], run_start: datetime, path: Path) -> None:
    """Write the CSV. Floats use repr (exact round trip), a missing headway is an empty cell, line ends are \\n."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for example in examples:
            f = example.features
            vector = f.vector()
            cells = [repr(v) if v == v else "" for v in vector]  # NaN (missing headway) -> empty
            writer.writerow([
                day_index(example, run_start), f.event_timestamp.isoformat(), f.vehicle_id, f.route_id,
                f.direction_id, f.num_stops, *cells, repr(example.target_occupancy_pct),
            ])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the LightGBM training table from the simulator.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--days", type=float, default=7, help="simulated days (default 7)")
    parser.add_argument("--start-date", type=date.fromisoformat, default=DEFAULT_START_DATE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")
    sys.stdout.reconfigure(encoding="utf-8")

    config = load_config(args.config)
    logger.info("simulating %.2f days with seed %d (about 10 seconds per simulated day)", args.days, config.simulation.seed)
    visits, run_start = simulate_visits(config, args.days, args.start_date)
    examples = training_examples(visits, load_leg_lengths(config.gtfs.processed_dir))
    write_examples(examples, run_start, args.out)

    per_day = Counter(day_index(e, run_start) for e in examples)
    print(f"{len(visits)} passenger events -> {len(examples)} training examples -> {args.out}")
    print("examples per day: " + ", ".join(f"day {d}: {n}" for d, n in sorted(per_day.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
