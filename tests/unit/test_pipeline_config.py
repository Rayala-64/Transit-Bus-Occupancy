"""Phase 3 settings: strict YAML, environment overrides, and where the password may come from."""

from __future__ import annotations

import pytest
import yaml
from pydantic import ValidationError

from simulator.models.pipeline_config import (
    MissingPasswordError,
    database_password,
    load_pipeline_config,
    read_env_file,
)

NO_ENV_FILE = "does-not-exist.env"


def test_the_real_config_loads():
    settings = load_pipeline_config("config/pipeline_config.yaml", environ={}, env_file=NO_ENV_FILE)
    assert settings.database.port == 5432 and settings.database.host == "localhost"


def test_environment_variables_override_host_and_port():
    env = {"POSTGRES_HOST": "timescaledb", "POSTGRES_PORT": "5544", "POSTGRES_DB": "other", "POSTGRES_USER": "me"}
    db = load_pipeline_config("config/pipeline_config.yaml", environ=env, env_file=NO_ENV_FILE).database
    assert (db.host, db.port, db.name, db.user) == ("timescaledb", 5544, "other", "me")


def test_the_env_file_is_used_but_a_real_variable_wins(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("POSTGRES_PORT=6000\nPOSTGRES_HOST=from-file\n", encoding="utf-8")
    db = load_pipeline_config("config/pipeline_config.yaml", environ={"POSTGRES_HOST": "from-env"}, env_file=env_file).database
    assert db.port == 6000 and db.host == "from-env"


def test_an_unknown_key_is_an_error(tmp_path):
    raw = yaml.safe_load(open("config/pipeline_config.yaml", encoding="utf-8"))
    raw["database"]["pasword"] = "typo"
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_pipeline_config(path, environ={}, env_file=NO_ENV_FILE)


def test_a_password_is_never_stored_in_the_config_file():
    text = open("config/pipeline_config.yaml", encoding="utf-8").read().lower()
    assert "password:" not in text


def test_the_password_comes_from_the_environment():
    assert database_password({"POSTGRES_PASSWORD": "s3cret"}, NO_ENV_FILE) == "s3cret"


def test_the_password_can_come_from_the_env_file(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("POSTGRES_PASSWORD='quoted pass'\n", encoding="utf-8")
    assert database_password({}, env_file) == "quoted pass"


def test_a_missing_password_gives_a_helpful_error():
    with pytest.raises(MissingPasswordError, match=r"\.env\.example"):
        database_password({}, NO_ENV_FILE)


def test_an_empty_password_counts_as_missing():
    with pytest.raises(MissingPasswordError):
        database_password({"POSTGRES_PASSWORD": ""}, NO_ENV_FILE)


def test_env_file_parser_skips_comments_and_blank_lines(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\n\nA=1\nB = two \nnot a pair\nC=\"x=y\"\n", encoding="utf-8")
    assert read_env_file(env_file) == {"A": "1", "B": "two", "C": "x=y"}


def test_a_missing_env_file_is_fine():
    assert read_env_file(NO_ENV_FILE) == {}
