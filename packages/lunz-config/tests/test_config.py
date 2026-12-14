"""lunz-config 单元测试。"""

from __future__ import annotations

import pytest
from lunz.config import LunzSettings, MissingConfigError, expand_env_placeholders, load_yaml_config
from pydantic import BaseModel


class DatabaseSettings(BaseModel):
    url: str = "postgresql://localhost/x"
    pool_size: int = 4


class AppSettings(LunzSettings):
    model_config = LunzSettings.model_config.copy()
    model_config["env_prefix"] = "TAPP_"

    service_name: str = "svc"
    database: DatabaseSettings = DatabaseSettings()
    secret_token: str = ""


def write_yaml(tmp_path, content: str):
    path = tmp_path / "config.yml"
    path.write_text(content, encoding="utf-8")
    return path


def test_expand_env_placeholders(monkeypatch) -> None:
    monkeypatch.setenv("MY_HOST", "db.internal")
    assert expand_env_placeholders("postgresql://${MY_HOST}:5432/x") == "postgresql://db.internal:5432/x"
    assert expand_env_placeholders("${MISSING:-fallback}") == "fallback"
    assert expand_env_placeholders("${REALLY_MISSING}") == "${REALLY_MISSING}"


def test_yaml_is_loaded_and_expanded(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MY_DB", "pg.internal")
    path = write_yaml(
        tmp_path,
        "service_name: from-yaml\ndatabase:\n  url: postgresql://${MY_DB}/x\n  pool_size: 8\n",
    )
    monkeypatch.setenv("TAPP_CONFIG", str(path))
    settings = AppSettings.load()
    assert settings.service_name == "from-yaml"
    assert settings.database.url == "postgresql://pg.internal/x"
    assert settings.database.pool_size == 8


def test_env_beats_yaml(tmp_path, monkeypatch) -> None:
    path = write_yaml(tmp_path, "service_name: from-yaml\n")
    monkeypatch.setenv("TAPP_CONFIG", str(path))
    monkeypatch.setenv("TAPP_SERVICE_NAME", "from-env")
    settings = AppSettings.load()
    assert settings.service_name == "from-env"


def test_nested_env_override(tmp_path, monkeypatch) -> None:
    path = write_yaml(tmp_path, "database:\n  pool_size: 8\n")
    monkeypatch.setenv("TAPP_CONFIG", str(path))
    monkeypatch.setenv("TAPP_DATABASE__POOL_SIZE", "16")
    settings = AppSettings.load()
    assert settings.database.pool_size == 16


def test_missing_required_lists_all(tmp_path, monkeypatch) -> None:
    class Strict(LunzSettings):
        model_config = LunzSettings.model_config.copy()
        model_config["env_prefix"] = "TS_"

        ucs_client_id: str
        ucs_client_secret: str

    monkeypatch.setenv("TS_CONFIG", str(tmp_path / "none.yml"))
    for key in list(__import__("os").environ):
        if key.startswith("TS_UCS"):
            monkeypatch.delenv(key)
    with pytest.raises(MissingConfigError) as exc_info:
        Strict.load()
    assert "ucs_client_id" in exc_info.value.missing
    assert "ucs_client_secret" in exc_info.value.missing


def test_redacted_dict_hides_secrets(tmp_path, monkeypatch) -> None:
    path = write_yaml(tmp_path, "service_name: svc\n")
    monkeypatch.setenv("TAPP_CONFIG", str(path))
    monkeypatch.setenv("TAPP_SECRET_TOKEN", "real-secret")
    settings = AppSettings.load()
    view = settings.redacted_dict()
    assert view["secret_token"] == "***"
    assert view["service_name"] == "svc"
    assert "real-secret" not in str(view)


def test_load_yaml_missing_file(tmp_path) -> None:
    assert load_yaml_config(tmp_path / "missing.yml") == {}
