"""配置装载与合并：环境变量 > YAML > 默认值，支持 `${VAR}` / `${VAR:-default}` 占位符展开。

修复网关 config.py 的两处缺陷（见技术实现文档 §2.3）：
- YAML 中的 `${VAR}` 占位符必须展开（K8s 里 Secret 经环境变量注入）；
- 环境变量优先级必须高于 YAML 文件值。

用法：

    class DatabaseSettings(BaseModel):
        url: str
        pool_size: int = 4

    class Settings(LunzSettings):
        service_name: str = "my-service"
        database: DatabaseSettings

    settings = Settings.load()  # 读取 AIGW_CONFIG / <APP>_CONFIG 指定路径
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

ENV_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
SENSITIVE_WORDS = ("secret", "password", "token", "key", "credential")


class MissingConfigError(RuntimeError):
    """必填配置缺失：启动时打印全部缺失项后退出，不要每缺一项重启一次。"""

    def __init__(self, missing: list[str]) -> None:
        self.missing = missing
        super().__init__("缺少必填配置：" + ", ".join(missing))


def expand_env_placeholders(text: str) -> str:
    """展开 `${VAR}` 与 `${VAR:-default}`；变量不存在且无默认值时原样保留（交给必填校验报错）。"""

    def replace(match: re.Match[str]) -> str:
        name, default = match.group(1), match.group(2)
        value = os.environ.get(name)
        if value is not None:
            return value
        if default is not None:
            return default
        return match.group(0)

    return ENV_PLACEHOLDER.sub(replace, text)


def _expand_node(node: Any) -> Any:
    if isinstance(node, str):
        return expand_env_placeholders(node)
    if isinstance(node, dict):
        return {key: _expand_node(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_expand_node(item) for item in node]
    return node


def load_yaml_config(path: str | Path) -> dict[str, Any]:
    """读取 YAML 并做占位符展开；文件不存在返回空字典。"""
    file_path = Path(path)
    if not file_path.exists():
        return {}
    raw = yaml.safe_load(file_path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise MissingConfigError([f"配置文件 {file_path} 顶层必须是对象"])
    expanded: dict[str, Any] = _expand_node(raw)
    return expanded


class YamlConfigSource(PydanticBaseSettingsSource):
    """YAML 文件配置源：优先级低于环境变量，高于默认值。"""

    def __init__(self, settings_cls: type[BaseSettings], config_file: str | Path | None) -> None:
        super().__init__(settings_cls)
        self._data = load_yaml_config(config_file) if config_file else {}

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        return self._data.get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        return self._data

    def __repr__(self) -> str:
        return f"YamlConfigSource(keys={sorted(self._data)})"


class LunzSettings(BaseSettings):
    """配置基类：环境变量 > YAML > 默认值。

    - YAML 路径：`LUNZ_CONFIG` 环境变量，或子类 `model_config` 里 `env_prefix` 对应的
      `<PREFIX>_CONFIG`（如 `AIGW_CONFIG`），默认 `conf/config.yml`。
    - 嵌套模型环境变量用双下划线：`DATABASE__URL`。
    - 子类可重写 `config_file_env_var()` 指定环境变量名。
    """

    model_config = SettingsConfigDict(
        env_nested_delimiter="__",
        extra="ignore",
    )

    @classmethod
    def config_file_env_var(cls) -> str:
        prefix = cls.model_config.get("env_prefix") or ""
        return f"{prefix.upper()}CONFIG" if prefix else "LUNZ_CONFIG"

    @classmethod
    def default_config_file(cls) -> Path:
        return Path("conf/config.yml")

    @classmethod
    def resolve_config_file(cls) -> Path | None:
        raw = os.environ.get(cls.config_file_env_var()) or os.environ.get("LUNZ_CONFIG")
        if raw:
            return Path(raw)
        default = cls.default_config_file()
        return default if default.exists() else None

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        yaml_source = YamlConfigSource(settings_cls, cls.resolve_config_file())
        # init（代码显式传入）> 环境变量 > YAML > 默认值；file_secret 次之
        return (init_settings, env_settings, dotenv_settings, yaml_source, file_secret_settings)

    @classmethod
    def load(cls, **overrides: Any) -> LunzSettings:
        """装载并校验；必填缺失时抛 MissingConfigError 并列出全部缺失项。"""
        try:
            return cls(**overrides)
        except ValidationError as exc:
            missing = sorted(
                {". ".join(str(part) for part in error["loc"]) for error in exc.errors() if error["type"] == "missing"}
            )
            if missing:
                raise MissingConfigError(missing) from exc
            raise

    def redacted_dict(self) -> dict[str, Any]:
        """导出用于启动日志的配置视图：键名含敏感词的值替换为 ***。"""

        def walk(node: Any, key_path: str) -> Any:
            if isinstance(node, dict):
                return {key: walk(value, f"{key_path}{key}") for key, value in node.items()}
            if isinstance(node, list):
                return [walk(item, key_path) for item in node]
            lowered = key_path.lower()
            if any(word in lowered for word in SENSITIVE_WORDS) and node not in (None, ""):
                return "***"
            return node

        result: dict[str, Any] = walk(self.model_dump(mode="python"), "")
        return result
