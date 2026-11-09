"""TC-K05: Spark can read our topic. Optional: skipped unless PySpark is installed."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys

import pytest

from tools.spark_readiness_check import EXIT_ENVIRONMENT_NOT_READY, check_messages, explain_spark_error
from simulator.kafka_publisher import KafkaPublisher
from tests.kafka.conftest import make_event as event


# --- The message checks: plain Python, always run ---


def good_row(i=0, vehicle="BMTC_R1_01"):
    return vehicle, event(vehicle, i).model_dump_json()


def test_good_messages_pass():
    assert check_messages([good_row(i) for i in range(10)], 10) is None


def test_too_few_messages_say_how_to_publish_more():
    reason = check_messages([good_row()], 10)
    assert "only 1 messages" in reason and "--publish" in reason


def test_invalid_json_is_reported():
    assert "not valid JSON" in check_messages([("k", "{broken")] * 10, 10)


def test_key_must_match_the_vehicle_in_the_payload():
    row = ("BMTC_R9_09", event("BMTC_R1_01", 0).model_dump_json())
    assert "does not match vehicle_id" in check_messages([row] * 10, 10)


def test_missing_event_id_is_reported():
    assert "missing event_id" in check_messages([("BMTC_R1_01", '{"vehicle_id": "BMTC_R1_01"}')] * 10, 10)


def test_a_missing_winutils_is_explained_as_a_machine_problem():
    error = RuntimeError("java.io.FileNotFoundException: HADOOP_HOME and hadoop.home.dir are unset. -see https://x")
    reason, code = explain_spark_error(error)
    assert code == EXIT_ENVIRONMENT_NOT_READY and "winutils" in reason and "not a Kafka" in reason


def test_any_other_spark_error_is_reported_as_a_failure_with_its_first_line():
    reason, code = explain_spark_error(RuntimeError("\nConnection refused\n  at some.java.Class"))
    assert code == 1 and reason == "Connection refused"


# --- The real thing: needs PySpark, Java and internet on the first run ---


SPARK_IMAGE = "bmtc-spark:4.3.0"


@pytest.mark.spark
def test_tc_k05_spark_in_docker_reads_ten_messages_from_a_topic(scratch_settings):
    """The path that works on Windows (Phase 3 PRD D1): Spark runs in Linux and reaches Kafka at kafka:29092."""
    if shutil.which("docker") is None:
        pytest.skip("Docker is not installed")
    if subprocess.run(["docker", "image", "inspect", SPARK_IMAGE], capture_output=True).returncode != 0:
        pytest.skip("the Spark image is not built yet (docker compose build spark)")

    publisher = KafkaPublisher(scratch_settings)
    for i in range(10):
        publisher.publish(event("BMTC_R1_01", i))
    publisher.close()
    topic = scratch_settings.topic_for_event("VEHICLE_TELEMETRY").name

    result = subprocess.run(
        ["docker", "compose", "run", "--rm", "-T", "spark", "python", "-m", "tools.spark_readiness_check",
         "--topic", topic, "--count", "10"],
        capture_output=True, text=True, encoding="utf-8", timeout=900,
    )
    assert result.returncode == 0, result.stdout[-1500:] + result.stderr[-800:]
    assert "PASS" in result.stdout


@pytest.mark.spark
def test_tc_k05_spark_reads_ten_messages_from_a_topic(scratch_settings):
    """The same check with Spark installed on the host itself. Skips on a Windows host without winutils.exe."""
    if importlib.util.find_spec("pyspark") is None:
        pytest.skip("PySpark is not installed (pip install -r requirements-spark.txt)")
    if shutil.which("java") is None:
        pytest.skip("Java is not installed")

    publisher = KafkaPublisher(scratch_settings)
    for i in range(10):
        publisher.publish(event("BMTC_R1_01", i))
    publisher.close()
    topic = scratch_settings.topic_for_event("VEHICLE_TELEMETRY").name

    result = subprocess.run(
        [sys.executable, "-m", "tools.spark_readiness_check", "--topic", topic, "--count", "10"],
        capture_output=True, text=True, encoding="utf-8", timeout=600,
    )
    if result.returncode == EXIT_ENVIRONMENT_NOT_READY:
        verdict = next((line for line in result.stdout.splitlines() if line.startswith("FAIL")), "see the output")
        pytest.skip(f"this machine cannot run Spark yet: {verdict}")
    assert result.returncode == 0, result.stdout + result.stderr[-800:]
    assert "PASS" in result.stdout
