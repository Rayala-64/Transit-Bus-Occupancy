"""Spark's progress files and the lag arithmetic (no database, no Kafka). The sample file is the real format Spark 4.3 wrote."""

from __future__ import annotations

import json
from pathlib import Path

from backend.metrics import compute_lag, latest_committed_offsets, quarantine_count


def write_batch(checkpoint: Path, batch: int, offsets: dict, committed: bool = True) -> None:
    (checkpoint / "offsets").mkdir(parents=True, exist_ok=True)
    (checkpoint / "commits").mkdir(parents=True, exist_ok=True)
    meta = json.dumps({"batchWatermarkMs": 0, "batchTimestampMs": 1, "conf": {"spark.sql.shuffle.partitions": "3"}})
    (checkpoint / "offsets" / str(batch)).write_text(f"v1\n{meta}\n{json.dumps(offsets)}\n", encoding="utf-8")
    if committed:
        (checkpoint / "commits" / str(batch)).write_text("v1\n{\"nextBatchWatermarkMs\":0}", encoding="utf-8")


def test_reads_the_newest_completed_batch(tmp_path):
    write_batch(tmp_path, 2, {"passenger-flow": {"0": 10, "1": 20}, "vehicle-telemetry": {"0": 100}})
    write_batch(tmp_path, 10, {"passenger-flow": {"0": 77, "1": 179}, "vehicle-telemetry": {"0": 2632}})
    batch, offsets = latest_committed_offsets(tmp_path)
    assert batch == 10 and offsets == {"passenger-flow": {0: 77, 1: 179}, "vehicle-telemetry": {0: 2632}}  # 10 beats 2 (numeric order)


def test_a_batch_that_was_planned_but_not_finished_is_ignored(tmp_path):
    write_batch(tmp_path, 4, {"t": {"0": 50}})
    write_batch(tmp_path, 5, {"t": {"0": 90}}, committed=False)  # Spark died while working on batch 5
    assert latest_committed_offsets(tmp_path) == (4, {"t": {0: 50}})


def test_a_half_written_offsets_file_falls_back_to_the_previous_batch(tmp_path):
    write_batch(tmp_path, 1, {"t": {"0": 5}})
    write_batch(tmp_path, 2, {"t": {"0": 9}})
    (tmp_path / "offsets" / "2").write_text("v1\n{", encoding="utf-8")
    assert latest_committed_offsets(tmp_path) == (1, {"t": {0: 5}})


def test_no_checkpoint_means_none(tmp_path):
    assert latest_committed_offsets(tmp_path / "missing") is None
    (tmp_path / "commits").mkdir()
    assert latest_committed_offsets(tmp_path) is None


def test_lag_is_topic_end_minus_spark_offset_per_partition():
    rows = compute_lag({("t", 0): 120, ("t", 1): 50, ("t", 2): 30}, {"t": {0: 100, 1: 50, 2: 31}})
    assert [(r["partition"], r["lag"]) for r in rows] == [(0, 20), (1, 0), (2, 0)]  # a stale end offset never gives negative lag


def test_lag_is_unknown_when_the_topic_end_could_not_be_read():
    assert compute_lag({}, {"t": {0: 5}})[0]["lag"] is None


def test_quarantine_count_counts_json_lines_and_skips_spark_metadata(tmp_path):
    (tmp_path / "_spark_metadata").mkdir()
    (tmp_path / "_spark_metadata" / "0").write_text("x\ny\n", encoding="utf-8")
    (tmp_path / "part-0.json").write_text('{"a":1}\n{"a":2}\n\n', encoding="utf-8")
    (tmp_path / "part-1.json").write_text('{"a":3}\n', encoding="utf-8")
    assert quarantine_count(tmp_path) == 3
    assert quarantine_count(tmp_path / "missing") == 0
