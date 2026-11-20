"""Loads the processed GTFS files into the reference tables, and answers "what is the next stop?".

The files come from Phase 1 (data/gtfs_processed/). Loading is an idempotent upsert, so it is safe to repeat.

Usage:  python -m db.gtfs_reference        (needs TimescaleDB running and the schema applied)
"""

from __future__ import annotations

import argparse
import csv
import logging
import sys
from pathlib import Path

import psycopg2
from psycopg2.extensions import connection as Connection

from db.db_writer import connect, upsert_many
from simulator.models.pipeline_config import MissingPasswordError, load_pipeline_config

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "pipeline_config.yaml"
DEFAULT_PROCESSED_DIR = Path(__file__).resolve().parent.parent / "data" / "gtfs_processed"
PROCESSED_DIR_CHECK = DEFAULT_PROCESSED_DIR / "route_stop_visits.csv"  # used by tests to skip when the feed was not processed

logger = logging.getLogger(__name__)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def reference_rows(processed_dir: str | Path) -> dict[str, list[dict]]:
    """The four reference tables as rows, read from the processed GTFS files."""
    folder = Path(processed_dir)
    return {
        "gtfs_routes": [
            {"route_id": r["route_id"], "route_short_name": r["route_short_name"], "route_long_name": r["route_long_name"]}
            for r in read_csv(folder / "routes.csv")
        ],
        "gtfs_stops": [
            {"stop_id": r["stop_id"], "stop_name": r["stop_name"], "stop_lat": float(r["stop_lat"]), "stop_lon": float(r["stop_lon"])}
            for r in read_csv(folder / "stops.csv")
        ],
        "gtfs_route_stops": [
            {"route_id": r["route_id"], "direction_id": int(r["direction_id"]), "stop_sequence": int(r["stop_sequence"]),
             "stop_id": r["stop_id"], "cum_dist_m": float(r["shape_dist_traveled_m"])}
            for r in read_csv(folder / "route_stop_visits.csv")
        ],
        "gtfs_shapes": [
            {"shape_id": r["shape_id"], "shape_pt_seq": int(r["shape_pt_sequence"]), "lat": float(r["shape_pt_lat"]),
             "lon": float(r["shape_pt_lon"]), "cum_dist_m": float(r["cum_dist_m"])}
            for r in read_csv(folder / "shapes.csv")
        ],
        "gtfs_route_shapes": [
            {"route_id": r["route_id"], "direction_id": int(r["direction_id"]), "shape_id": r["shape_id"], "headsign": r["trip_headsign"]}
            for r in read_csv(folder / "trips.csv")
        ],
    }


def load_gtfs(conn: Connection, processed_dir: str | Path = DEFAULT_PROCESSED_DIR, page_size: int = 1000) -> dict[str, int]:
    """Write the reference tables in one transaction. Returns rows per table."""
    return upsert_many(conn, reference_rows(processed_dir), page_size)


def next_stop_lookup(conn: Connection) -> dict[tuple[str, int, int], str]:
    """(route_id, direction_id, stop_sequence) -> stop_id, for every stop of every leg."""
    with conn.cursor() as cursor:
        cursor.execute("SELECT route_id, direction_id, stop_sequence, stop_id FROM gtfs_route_stops")
        return {(route, int(direction), int(sequence)): stop for route, direction, sequence, stop in cursor.fetchall()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load the GTFS reference tables into TimescaleDB.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--processed-dir", type=Path, default=DEFAULT_PROCESSED_DIR)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")

    settings = load_pipeline_config(args.config)
    try:
        conn = connect(settings.database)
    except MissingPasswordError as error:
        logger.error("%s", error)
        return 1
    except psycopg2.OperationalError as error:
        logger.error("cannot connect to the database (docker compose up -d timescaledb; python -m db.apply_schema): %s", str(error).strip())
        return 1
    try:
        written = load_gtfs(conn, args.processed_dir, settings.database.insert_page_size)
    except psycopg2.errors.UndefinedTable:
        logger.error("the tables do not exist yet. Run: python -m db.apply_schema")
        return 1
    finally:
        conn.close()
    print("GTFS reference loaded: " + ", ".join(f"{table}={count}" for table, count in written.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
