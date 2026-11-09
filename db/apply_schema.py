"""Creates the TimescaleDB tables from db/init_schema.sql. Safe to run again at any time.

Usage:
    docker compose up -d timescaledb        (needs a .env file: copy .env.example to .env)
    python -m db.apply_schema
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import psycopg2
from psycopg2.extensions import connection as Connection

from db.db_writer import connect
from simulator.models.pipeline_config import MissingPasswordError, load_pipeline_config

SCHEMA_FILE = Path(__file__).resolve().parent / "init_schema.sql"
DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / "config" / "pipeline_config.yaml"

logger = logging.getLogger(__name__)


def apply_schema(conn: Connection, schema_file: Path = SCHEMA_FILE) -> None:
    """Run the SQL file in one transaction. Every statement uses IF NOT EXISTS, so repeating it is harmless."""
    script = schema_file.read_text(encoding="utf-8")
    with conn:
        with conn.cursor() as cursor:
            cursor.execute(script)


def hypertables(conn: Connection) -> list[str]:
    """Names of the hypertables visible in the current schema."""
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT hypertable_name FROM timescaledb_information.hypertables "
            "WHERE hypertable_schema = current_schema() ORDER BY 1"
        )
        return [row[0] for row in cursor.fetchall()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create the TimescaleDB tables.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")

    settings = load_pipeline_config(args.config)
    try:
        conn = connect(settings.database)
    except MissingPasswordError as error:
        logger.error("%s", error)
        return 1
    except psycopg2.OperationalError as error:
        db = settings.database
        logger.error(
            "cannot connect to %s:%s (database %s, user %s). Is it running (docker compose up -d timescaledb) "
            "and does POSTGRES_PASSWORD match the one the database was first created with? %s",
            db.host, db.port, db.name, db.user, str(error).strip(),
        )
        return 1
    try:
        apply_schema(conn)
        print("Schema applied. Hypertables: " + ", ".join(hypertables(conn)))
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
