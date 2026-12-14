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
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

ENV_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
SENSITIVE_WORDS = ("secret", "password", "token", "key", "credential")

# 当次装载要并入 YAML 层的配置中心 overlay（load 期间有效；构造是同步单线程，无竞态）
_REMOTE_OVERLAY: ContextVar[dict[str, Any] | None] = ContextVar("lunz_remote_overlay", default=None)


class ApolloBootstrap(BaseModel):
    """Apollo 引导配置（本身是启动硬性配置，放 config.yml / 环境变量）。"""

    server_url: str = ""
    app_id: str = ""
    cluster: str = "default"
    secret: str = ""
    namespaces: list[str] = Field(default_factory=lambda: ["application"])


class NacosBootstrap(BaseModel):
    """Nacos 引导配置。"""

    server_url: str = ""
    username: str = ""
    password: str = ""
    namespace_id: str = ""
    group: str = "DEFAULT_GROUP"
    data_ids: list[str] = Field(default_factory=list)


class ConfigCenterSettings(BaseModel):
    """配置中心引导块：enable 后启动期从远程拉取 overlay 并入配置。

    定位：**启动期硬性配置的外部化**，与 config.yml 同语义（不做热生效）。
    优先级：环境变量 > 配置中心 > YAML 文件 > 默认值。
    required=True（默认）时拉取失败即中止启动——配置中心承载的多为数据库、
    Redis 这类缺了根本起不来的配置，降级启动没有意义；确实可选的场景再关。
    """

    enabled: bool = False
    provider: str = ""  # apollo / nacos
    required: bool = True
    apollo: ApolloBootstrap = Field(default_factory=ApolloBootstrap)
    nacos: NacosBootstrap = Field(default_factory=NacosBootstrap)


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

    @classmethod
    def from_data(cls, settings_cls: type[BaseSettings], data: dict[str, Any]) -> YamlConfigSource:
        """用已装载/合并好的数据构造（配置中心 overlay 并入走这里）。"""
        source = cls(settings_cls, None)
        source._data = data
        return source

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

    # 配置中心引导：默认未启用，对既有服务零影响
    config_center: ConfigCenterSettings = Field(default_factory=ConfigCenterSettings)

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
        yaml_data = load_yaml_config(cls.resolve_config_file() or "") if cls.resolve_config_file() else {}
        overlay = _REMOTE_OVERLAY.get()
        if overlay:
            from lunz.config.remote import deep_merge

            yaml_data = deep_merge(yaml_data, overlay)
        yaml_source = YamlConfigSource.from_data(settings_cls, yaml_data)
        # init（代码显式传入）> 环境变量 > （YAML+配置中心） > 默认值；file_secret 次之
        return (init_settings, env_settings, dotenv_settings, yaml_source, file_secret_settings)

    @classmethod
    def load(cls, *, remote_overlay: dict[str, Any] | None = None, **overrides: Any) -> LunzSettings:
        """装载并校验；必填缺失时抛 MissingConfigError 并列出全部缺失项。

        remote_overlay：配置中心拉取的覆盖层，并入 YAML 优先级层（环境变量之下）。
        """
        token = _REMOTE_OVERLAY.set(remote_overlay) if remote_overlay is not None else None
        try:
            return cls(**overrides)
        except ValidationError as exc:
            missing = sorted(
                {". ".join(str(part) for part in error["loc"]) for error in exc.errors() if error["type"] == "missing"}
            )
            if missing:
                raise MissingConfigError(missing) from exc
            raise
        finally:
            if token is not None:
                _REMOTE_OVERLAY.reset(token)

    @classmethod
    async def load_remote(cls, **overrides: Any) -> LunzSettings:
        """两阶段装载：先静态 bootstrap → 启用配置中心则拉取 overlay → 并入重载。

        - config_center.enabled=False（默认）：等价于 load()，零开销；
        - 拉取失败：required=True 抛 RemoteConfigError 中止启动；
          required=False 记 warning 后按无 overlay 继续（仅适合可选配置场景）。
        """
        import logging

        from lunz.config.remote import RemoteConfigError, fetch_remote_overlay

        bootstrap = cls.load(**overrides)
        center = bootstrap.config_center
        if not center.enabled:
            return bootstrap
        try:
            overlay = await fetch_remote_overlay(center)
        except RemoteConfigError:
            if center.required:
                raise
            logging.getLogger("lunz.config").warning(
                "配置中心拉取失败，按 required=false 降级为本地配置启动", exc_info=True
            )
            return bootstrap
        return cls.load(remote_overlay=overlay, **overrides)

    @classmethod
    def load_remote_sync(cls, **overrides: Any) -> LunzSettings:
        """load_remote 的同步版本：只能在还没有事件循环的启动早期调用。"""
        import asyncio

        return asyncio.run(cls.load_remote(**overrides))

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
