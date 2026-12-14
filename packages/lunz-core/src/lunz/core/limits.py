"""入参上限：在调外部服务前拒绝超大、超深嵌套输入（对齐 CRM AI input_limits 思路）。"""

from __future__ import annotations

import json
from typing import Any

from lunz.core.errors import PayloadTooLarge


def json_bytes(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def _check_text(value: str, path: str, max_text_chars: int) -> None:
    if len(value) > max_text_chars:
        raise PayloadTooLarge(f"{path} 文本长度 {len(value)} 超过上限 {max_text_chars}")


def _check_node(
    node: Any,
    path: str,
    depth: int,
    *,
    max_depth: int,
    max_items: int,
    max_text_chars: int,
) -> None:
    if depth > max_depth:
        raise PayloadTooLarge(f"{path} 嵌套深度超过上限 {max_depth}")
    if isinstance(node, str):
        _check_text(node, path, max_text_chars)
    elif isinstance(node, dict):
        if len(node) > max_items:
            raise PayloadTooLarge(f"{path} 键数量 {len(node)} 超过上限 {max_items}")
        for key, child in node.items():
            _check_node(
                child,
                f"{path}.{key}",
                depth + 1,
                max_depth=max_depth,
                max_items=max_items,
                max_text_chars=max_text_chars,
            )
    elif isinstance(node, (list, tuple)):
        if len(node) > max_items:
            raise PayloadTooLarge(f"{path} 元素数量 {len(node)} 超过上限 {max_items}")
        for index, child in enumerate(node):
            _check_node(
                child,
                f"{path}[{index}]",
                depth + 1,
                max_depth=max_depth,
                max_items=max_items,
                max_text_chars=max_text_chars,
            )


def validate_payload(
    payload: Any,
    *,
    max_bytes: int = 1_000_000,
    max_depth: int = 12,
    max_items: int = 500,
    max_text_chars: int = 200_000,
    label: str = "输入",
) -> None:
    """对 JSON 入参做整体与结构性上限校验，超限抛 PayloadTooLarge。"""
    size = json_bytes(payload)
    if size > max_bytes:
        raise PayloadTooLarge(f"{label}大小 {size} 字节超过上限 {max_bytes}")
    _check_node(payload, label, 0, max_depth=max_depth, max_items=max_items, max_text_chars=max_text_chars)
