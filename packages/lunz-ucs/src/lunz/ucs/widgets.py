"""从用户中心菜单树提取已授权的 widget id（对齐 Java WidgetAuthorisation 逻辑）。

菜单树结构：节点可有 widgets / children / data（大小写字段名均兼容），
widget 中 authorised=true 且 id 非空的进入授权集合。
"""

from __future__ import annotations

from typing import Any


def _first(node: dict[str, Any], key_lower: str) -> Any:
    if key_lower in node:
        return node[key_lower]
    capitalized = key_lower[0].upper() + key_lower[1:]
    return node.get(capitalized)


def _collect(node: Any, out: set[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _collect(item, out)
        return
    if not isinstance(node, dict):
        return
    widgets = _first(node, "widgets")
    if isinstance(widgets, list):
        for widget in widgets:
            if not isinstance(widget, dict):
                continue
            if _first(widget, "authorised") is not True:
                continue
            widget_id = _first(widget, "id")
            if isinstance(widget_id, str) and widget_id.strip():
                out.add(widget_id.strip())
    for key in ("children", "data"):
        child = _first(node, key)
        if child is not None:
            _collect(child, out)


def authorised_widget_ids(menu_tree: Any) -> set[str]:
    """从菜单 JSON（已解析的对象）收集全部已授权 widget id。"""
    out: set[str] = set()
    if menu_tree is not None:
        _collect(menu_tree, out)
    return out


def allows(held: set[str], required: list[str] | tuple[str, ...] | None) -> bool:
    """要求为空放行；否则持有任一 id 即放行。"""
    if not required:
        return True
    if not held:
        return False
    return any(item in held for item in required if item)
