"""The Spark container's set-up files: package pins match the project, and the compose file keeps both Kafka doors."""

from __future__ import annotations

import re
from pathlib import Path

import yaml


def pins(path: str) -> dict[str, str]:
    found = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z0-9_.\-]+)==([\w.]+)", line.strip())
        if match:
            found[match.group(1).lower().replace("_", "-")] = match.group(2)
    return found


COMPOSE = yaml.safe_load(Path("docker-compose.yml").read_text(encoding="utf-8"))


def test_every_package_in_the_image_has_the_same_version_as_the_project():
    image = pins("infra/spark/requirements.txt")
    project = {**pins("requirements.txt"), **pins("requirements-spark.txt")}
    assert image, "no pins found in infra/spark/requirements.txt"
    for name, version in image.items():
        assert project.get(name) == version, f"{name}: image has {version}, project has {project.get(name)}"


def test_the_image_has_what_the_spark_job_will_import():
    assert {"pyspark", "lightgbm", "psycopg2-binary", "pydantic", "pyyaml", "numpy"} <= set(pins("infra/spark/requirements.txt"))


def test_kafka_is_reachable_from_the_host_and_from_inside_docker():
    env = COMPOSE["services"]["kafka"]["environment"]
    advertised = env["KAFKA_ADVERTISED_LISTENERS"]
    assert "PLAINTEXT://localhost:9092" in advertised  # the host door is unchanged
    assert "INTERNAL://kafka:29092" in advertised  # the Docker door
    assert "INTERNAL://:29092" in env["KAFKA_LISTENERS"]
    assert env["KAFKA_LISTENER_SECURITY_PROTOCOL_MAP"].count("PLAINTEXT") >= 3
    assert "9092:9092" in COMPOSE["services"]["kafka"]["ports"]


def test_the_host_still_uses_localhost_and_the_container_uses_the_internal_door():
    host = yaml.safe_load(Path("config/kafka_config.yaml").read_text(encoding="utf-8"))["bootstrap_servers"]
    assert host == "localhost:9092"
    assert COMPOSE["services"]["spark"]["environment"]["KAFKA_BOOTSTRAP_SERVERS"] == "kafka:29092"


def test_spark_only_starts_when_asked_for_and_waits_for_its_dependencies():
    spark = COMPOSE["services"]["spark"]
    assert spark["profiles"] == ["spark"]
    assert spark["depends_on"]["kafka"]["condition"] == "service_healthy"
    assert spark["depends_on"]["timescaledb"]["condition"] == "service_healthy"


def test_the_spark_container_gets_the_database_password_from_the_environment_not_from_the_file():
    password = COMPOSE["services"]["spark"]["environment"]["POSTGRES_PASSWORD"]
    assert password == "${POSTGRES_PASSWORD}"


def test_the_container_uses_the_database_port_inside_docker():
    environment = COMPOSE["services"]["spark"]["environment"]
    assert environment["POSTGRES_HOST"] == "timescaledb" and environment["POSTGRES_PORT"] == "5432"
