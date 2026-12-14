"""远程配置中心：overlay 拉取、解析与合并（Apollo / Nacos）。

分层定位（与系统设置 sys_settings 的边界）：
- 配置中心与 config.yml 同为**启动期硬性配置**，只是存放位置从文件挪到了
  公司统一的配置中心——读取发生在启动期，不做热生效（运行期调参请用
  各服务的 sys_settings 机制）；
- 优先级：**环境变量 > 配置中心 > YAML 文件 > 默认值**（与 Spring Cloud 一致：
  远程覆盖文件、环境变量最高）。

键形约定：
- properties 类型命名空间的扁平键按 `.` 展开为嵌套：`redis.host` → {"redis": {"host": ...}}；
- `.yaml/.yml/.json` 类型命名空间解析后按原结构合并；
- 多个命名空间按声明顺序依次合并，**后者覆盖前者**。
"""

from __future__ import annotations

import json
import logging
from typing import Any

import yaml

logger = logging.getLogger("lunz.config.remote")


class RemoteConfigError(RuntimeError):
    """配置中心拉取失败或内容解析失败。required=True 时启动应当中止。"""


def parse_properties(text: str) -> dict[str, str]:
    """解析 properties 格式（key=value / key:value / 注释 # ! / 空行）。

    不做转义符展开（\\\\n \\\\t 等）——企业配置中心里的值基本是字面量，
    真需要转义语义的场景极少，展开反而容易出错。
    """
    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("!"):
            continue
        for sep in ("=", ":"):
            if sep in line:
                key, _, value = line.partition(sep)
                result[key.strip()] = value.strip()
                break
        else:
            result[line] = ""  # 裸键视为空串值（Java Properties 同语义）
    return result


def parse_content(content: str, format_hint: str) -> dict[str, Any]:
    """按格式提示解析配置文本为 dict。

    format_hint：namespace/dataId 后缀或显式格式名——properties / yaml(yml) / json。
    非键值型内容（xml/txt 等）无法并入 overlay，抛 RemoteConfigError 由调用方决定。
    """
    hint = format_hint.lower().lstrip(".")
    if hint in ("yaml", "yml"):
        data = yaml.safe_load(content) or {}
    elif hint == "json":
        data = json.loads(content or "{}")
    elif hint in ("properties", "txt", ""):
        data = parse_properties(content)
    else:
        raise RemoteConfigError(f"不支持的配置格式：{format_hint}（仅支持 properties/yaml/json）")
    if not isinstance(data, dict):
        raise RemoteConfigError(f"配置内容解析结果不是对象（格式 {format_hint}）")
    return data


def expand_dotted_keys(flat: dict[str, Any]) -> dict[str, Any]:
    """扁平点分键展开为嵌套 dict：{"a.b": 1} → {"a": {"b": 1}}。

    已是嵌套的值原样保留；键冲突时嵌套结构优先（后写不覆盖已有子树，
    同名叶子后写覆盖先写——与 deep_merge 的语义一致）。
    """
    result: dict[str, Any] = {}
    for key, value in flat.items():
        if "." not in key:
            existing = result.get(key)
            if isinstance(existing, dict) and not isinstance(value, dict):
                continue  # 已有子树不被叶子覆盖
            result[key] = value
            continue
        node = result
        parts = key.split(".")
        for part in parts[:-1]:
            child = node.get(part)
            if not isinstance(child, dict):
                child = {}
                node[part] = child
            node = child
        node[parts[-1]] = value
    return result


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """递归合并：override 覆盖 base；两边都是 dict 时递归，否则 override 整体替换。

    返回新 dict，入参不被修改。
    """
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        existing = merged.get(key)
        if isinstance(existing, dict) and isinstance(value, dict):
            merged[key] = deep_merge(existing, value)
        else:
            merged[key] = value
    return merged


def merge_namespace_overlay(overlay: dict[str, Any], content: str, format_hint: str) -> dict[str, Any]:
    """解析一份命名空间内容并合并进 overlay（点分键展开 + 深合并）。"""
    parsed = parse_content(content, format_hint)
    expanded = expand_dotted_keys(parsed)
    return deep_merge(overlay, expanded)


async def fetch_remote_overlay(config: Any) -> dict[str, Any]:
    """按 bootstrap 配置拉取配置中心 overlay（异步）。

    config 形态（pydantic 模型或简单命名空间均可，按属性读取）：
      provider: "apollo" | "nacos"
      apollo/nacos: 各 provider 的连接参数（见 apollo.py / nacos.py docstring）

    失败抛 RemoteConfigError；provider 未启用返回空 dict。
    """
    provider = getattr(config, "provider", "") or ""
    if provider == "apollo":
        from lunz.config.apollo import fetch_apollo_overlay

        return await fetch_apollo_overlay(getattr(config, "apollo", None))
    if provider == "nacos":
        from lunz.config.nacos import fetch_nacos_overlay

        return await fetch_nacos_overlay(getattr(config, "nacos", None))
    raise RemoteConfigError(f"不认识的配置中心 provider：{provider!r}（支持 apollo/nacos）")


__all__ = [
    "RemoteConfigError",
    "deep_merge",
    "expand_dotted_keys",
    "fetch_remote_overlay",
    "merge_namespace_overlay",
    "parse_content",
    "parse_properties",
]
