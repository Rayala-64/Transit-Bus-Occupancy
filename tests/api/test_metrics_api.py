"""GET /api/system/metrics: every section answers on its own, even when another part of the pipeline is down."""

from __future__ import annotations

import pytest

from backend.metrics import MetricsSources
from tests.api.conftest import DownSource
from tests.api.seed import alert, leg_stop_ids, put, telemetry
from tests.unit.test_metrics import write_batch


@pytest.fixture
def stops(db, gtfs_loaded):
    return leg_stop_ids(db)


def test_row_counts_buses_and_latest_time(client, db, stops):
    put(db, "vehicle_telemetry", [telemetry(stops, "BMTC_R9_01", 5, 100), telemetry(stops, "BMTC_R9_02", 5, 100)])
    put(db, "alerts", [alert(1, 100)])
    body = client.get("/api/system/metrics").json()
    assert body["database"]["status"] == "up" and body["database"]["buses_reporting"] == 2
    assert body["database"]["rows"]["vehicle_telemetry"] == 2 and body["database"]["rows"]["alerts"] == 1
    assert body["database"]["rows"]["predictions"] == 0
    assert body["database"]["latest_event_time"].startswith("2026-11-09T08:01:40")


def test_no_spark_checkpoint_yet_is_reported_not_failed(client):
    body = client.get("/api/system/metrics").json()
    assert body["kafka"] == {"status": "no_checkpoint", "batch": None, "partitions": [], "total_lag": None}
    assert body["quarantine_count"] == 0


def test_dead_kafka_broker_gives_status_unavailable_quickly(client_factory, tmp_path):
    write_batch(tmp_path / "checkpoints" / "events", 3, {"vehicle-telemetry": {"0": 10, "1": 20, "2": 30}})
    client = client_factory(metrics_sources=MetricsSources(tmp_path / "checkpoints", tmp_path / "q", "localhost:1", 0.5))
    body = client.get("/api/system/metrics").json()
    assert body["kafka"]["status"] == "unavailable" and body["kafka"]["batch"] == 3 and body["kafka"]["total_lag"] is None
    assert body["database"]["status"] == "up"  # the other sections are unaffected


def test_database_down_still_answers_with_the_other_sections(client_factory, tmp_path):
    (tmp_path / "quarantine").mkdir()
    (tmp_path / "quarantine" / "part-0.json").write_text('{"bad":1}\n{"bad":2}\n', encoding="utf-8")
    client = client_factory(DownSource())
    body = client.get("/api/system/metrics").json()
    assert body["database"]["status"] == "down" and body["quarantine_count"] == 2


def test_pipeline_topics_endpoint_answers_even_when_the_broker_is_down(client):
    body = client.get("/api/pipeline/topics").json()  # the default test sources point at a dead broker
    assert body["status"] == "unavailable" and body["topics"] == [] and body["spark_batch"] is None
