"""The Pipeline monitor's numbers: topic/partition/offset rows and what happens when the broker or Spark is missing."""

from __future__ import annotations

from backend import pipeline
from backend.metrics import MetricsSources
from tests.unit.test_metrics import write_batch

WATERMARKS = {
    "vehicle-telemetry": {0: (0, 100), 1: (0, 80), 2: (10, 60)},
    "alerts": {0: (0, 5)},
}


def test_rows_show_offsets_messages_and_spark_progress_for_input_topics():
    committed = {"vehicle-telemetry": {0: 90, 1: 80, 2: 60}}
    topics = {t["name"]: t for t in pipeline.build_topics(WATERMARKS, committed)}
    telemetry = topics["vehicle-telemetry"]
    assert telemetry["tracked_by_spark"] is True
    assert [(r["partition"], r["start_offset"], r["end_offset"], r["messages"], r["spark_offset"], r["lag"]) for r in telemetry["partitions"]] == [
        (0, 0, 100, 100, 90, 10), (1, 0, 80, 80, 80, 0), (2, 10, 60, 50, 60, 0)]
    assert telemetry["total_messages"] == 230 and telemetry["total_end_offset"] == 240 and telemetry["total_lag"] == 10


def test_a_topic_spark_does_not_read_has_no_spark_numbers():
    alerts = {t["name"]: t for t in pipeline.build_topics(WATERMARKS, {"vehicle-telemetry": {0: 1}})}["alerts"]
    assert alerts["tracked_by_spark"] is False and alerts["total_lag"] is None
    assert alerts["partitions"][0]["spark_offset"] is None and alerts["partitions"][0]["lag"] is None and alerts["total_messages"] == 5


def test_without_a_spark_checkpoint_nothing_is_tracked():
    assert all(not t["tracked_by_spark"] and t["total_lag"] is None for t in pipeline.build_topics(WATERMARKS, None))


def test_lag_is_never_negative_and_topics_are_sorted():
    topics = pipeline.build_topics({"b": {0: (0, 5)}, "a": {0: (0, 5)}}, {"a": {0: 9}})
    assert [t["name"] for t in topics] == ["a", "b"] and topics[0]["partitions"][0]["lag"] == 0


def test_an_empty_broker_gives_no_topics():
    assert pipeline.build_topics({}, None) == []


def test_dead_broker_reports_unavailable_but_still_reports_spark_batch(tmp_path):
    write_batch(tmp_path / "checkpoints" / "events", 4, {"vehicle-telemetry": {"0": 1}})
    answer = pipeline.pipeline_topics(MetricsSources(tmp_path / "checkpoints", tmp_path / "q", "localhost:1", 0.5))
    assert answer["status"] == "unavailable" and answer["spark_batch"] == 4 and answer["topics"] == []


def test_a_live_answer_combines_broker_and_checkpoint(tmp_path, monkeypatch):
    write_batch(tmp_path / "checkpoints" / "events", 7, {"vehicle-telemetry": {"0": 90, "1": 80, "2": 60}})
    monkeypatch.setattr(pipeline, "read_watermarks", lambda sources: WATERMARKS)
    answer = pipeline.pipeline_topics(MetricsSources(tmp_path / "checkpoints", tmp_path / "q", "unused", 0.5))
    assert answer["status"] == "ok" and answer["spark_batch"] == 7
    assert {t["name"] for t in answer["topics"]} == {"vehicle-telemetry", "alerts"} and answer["server_time"]
