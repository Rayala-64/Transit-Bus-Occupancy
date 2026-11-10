"""Set-up for tests that run the real Spark job in Docker against the real Kafka and TimescaleDB.

SKIPPED (not passed) unless all of these are in place:
    docker compose up -d            Kafka and TimescaleDB running
    python -m db.apply_schema       the tables exist
    docker compose build spark      the Spark image exists

Each test uses its own throw-away Kafka topics and its own checkpoint folder, and test events use vehicle ids
BMTC_R9_nn, which the simulator never produces, so the real data is never touched. Cleanup removes those rows.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg2
import pytest
from confluent_kafka import Producer

from db.apply_schema import apply_schema
from db.db_writer import connect
from db.gtfs_reference import load_gtfs
from db.windows import refresh_windows
from simulator.models.pipeline_config import MissingPasswordError, load_pipeline_config
from tests.kafka.conftest import admin, kafka_settings, scratch_settings  # noqa: F401  (fixtures reused here)
from simulator.models.events import PassengerFlowEvent
from tests.unit.test_event_validation import passenger

SPARK_IMAGE = "bmtc-spark:4.3.0"
RUNS_DIR = Path("data/test_runs")
T0 = datetime(2026, 11, 9, 8, 0, tzinfo=UTC)
TEST_VEHICLES = "BMTC_R9_%"


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/spark/" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.spark)


@pytest.fixture(scope="session")
def spark_image():
    if shutil.which("docker") is None:
        pytest.skip("Docker is not installed")
    if subprocess.run(["docker", "image", "inspect", SPARK_IMAGE], capture_output=True).returncode != 0:
        pytest.skip("the Spark image is not built yet (docker compose build spark)")


@pytest.fixture
def real_db(spark_image) -> Iterator:
    """A connection to the real TimescaleDB, with all BMTC_R9_* test rows removed before and after the test."""
    settings = load_pipeline_config("config/pipeline_config.yaml")
    try:
        conn = connect(settings.database)
    except MissingPasswordError as error:
        pytest.skip(str(error))
    except psycopg2.OperationalError as error:
        pytest.skip(f"no TimescaleDB at {settings.database.host}:{settings.database.port} ({str(error).strip()[:80]})")
    apply_schema(conn)
    load_gtfs(conn)  # the job needs the next-stop lookup; loading is idempotent

    def clean() -> None:
        with conn, conn.cursor() as cursor:
            for table in ("passenger_flow", "vehicle_telemetry", "occupancy_state", "predictions", "alerts"):
                cursor.execute(f"DELETE FROM {table} WHERE vehicle_id LIKE %s", (TEST_VEHICLES,))
            # The 5-minute summaries of the test hours are rebuilt from whatever real events remain there.
            low, high = T0 - timedelta(hours=1), T0 + timedelta(hours=3)
            cursor.execute("DELETE FROM window_aggregate WHERE window_start >= %s AND window_start < %s", (low, high))
            refresh_windows(cursor, low, high)

    clean()
    yield conn
    clean()
    conn.close()


@pytest.fixture
def run_dir() -> Iterator[Path]:
    """A private folder for one test's Spark checkpoints and quarantine files (on the host, mounted in Docker)."""
    path = RUNS_DIR / uuid.uuid4().hex[:8]
    path.mkdir(parents=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


def topic_prefix(settings) -> str:
    """The text the scratch topics have in front of the real names, e.g. 'test-1a2b3c4d-'."""
    name = settings.topic_for_event("VEHICLE_TELEMETRY").name
    return name[: -len("vehicle-telemetry")]


def run_job(settings, run_dir: Path, timeout: int = 900) -> subprocess.CompletedProcess:
    """Run the job in the Spark container on the scratch topics: process everything there, then stop.

    --topic-prefix makes the job read AND write the throw-away topics, so the real topics are never touched.
    """
    return subprocess.run(
        ["docker", "compose", "run", "--rm", "-T", "spark", "python", "-m", "streaming.spark_streaming_job",
         "--available-now", "--topic-prefix", topic_prefix(settings),
         "--checkpoint-dir", (run_dir / "checkpoints").as_posix(), "--quarantine-dir", (run_dir / "quarantine").as_posix()],
        capture_output=True, text=True, encoding="utf-8", timeout=timeout,
    )


def send_raw(bootstrap: str, topic: str, messages: list[tuple[str, str]]) -> None:
    """Send (key, value) strings exactly as given, so malformed messages can be published."""
    producer = Producer({"bootstrap.servers": bootstrap})
    for key, value in messages:
        producer.produce(topic, key=key, value=value)
    assert producer.flush(30) == 0


def make_passenger_event(number: int, vehicle: str, seconds: int):
    """A valid passenger event for test vehicle `vehicle`, `seconds` after T0. `number` makes the event_id unique."""
    event = passenger(number, vehicle=vehicle)
    return event.model_copy(update={"event_timestamp": T0 + timedelta(seconds=seconds)})


def read_quarantine(run_dir: Path) -> list[dict]:
    records = []
    for file in sorted((run_dir / "quarantine").glob("part-*.json")):
        records += [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]
    return records


def passenger_rows(conn) -> list[tuple]:
    with conn.cursor() as cursor:
        cursor.execute("SELECT event_id, vehicle_id, event_timestamp FROM passenger_flow WHERE vehicle_id LIKE %s ORDER BY 3, 2",
                       (TEST_VEHICLES,))
        return cursor.fetchall()


def make_stop_event(number: int, vehicle: str, sequence: int, stop_id: str, seconds: int, previous: int, boarding: int,
                    alighting: int, route_id: str = "1097", direction_id: int = 0) -> PassengerFlowEvent:
    """A valid passenger event at a chosen stop of a real route, `seconds` after T0."""
    current = previous + boarding - alighting
    return PassengerFlowEvent(
        event_id=f"evt_pax_{number:016x}", event_timestamp=T0 + timedelta(seconds=seconds), ingested_at=T0, vehicle_id=vehicle,
        route_id=route_id, trip_id="4759", direction_id=direction_id, stop_sequence=sequence, stop_id=stop_id,
        boarding_count=boarding, alighting_count=alighting, previous_occupancy=previous, current_occupancy=current,
        total_capacity=60, available_capacity=60 - current, seated_passengers=min(current, 40),
        standing_passengers=max(0, current - 40),
    )


def start_job(settings, run_dir: Path, name: str, log_name: str = "job.log") -> subprocess.Popen:
    """Start the job in the background in continuous mode (like a real deployment). Output goes to a file in run_dir."""
    log = (run_dir / log_name).open("w", encoding="utf-8")
    return subprocess.Popen(
        ["docker", "compose", "run", "--rm", "-T", "--name", name, "spark", "python", "-m", "streaming.spark_streaming_job",
         "--topic-prefix", topic_prefix(settings),
         "--checkpoint-dir", (run_dir / "checkpoints").as_posix(), "--quarantine-dir", (run_dir / "quarantine").as_posix()],
        stdout=log, stderr=subprocess.STDOUT,
    )


def stop_job(name: str, process: subprocess.Popen) -> None:
    """Stop the container (docker rm -f) and wait for the starter process to end."""
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)
    try:
        process.wait(timeout=60)
    except subprocess.TimeoutExpired:
        process.kill()


def kill_job(name: str, process: subprocess.Popen) -> None:
    """A hard stop, like a crash or a power cut: SIGKILL, no chance to finish the batch or flush anything."""
    subprocess.run(["docker", "kill", name], capture_output=True)
    try:
        process.wait(timeout=60)
    except subprocess.TimeoutExpired:
        process.kill()
    subprocess.run(["docker", "rm", "-f", name], capture_output=True)  # make sure the name is free
