"""分页 SQL 助手：offset 分页与 keyset 分页片段。

只允许白名单列做排序键，杜绝注入。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from lunz.core.errors import BadRequest


def validate_sort_column(column: str, allowed: Sequence[str]) -> str:
    if column not in allowed:
        raise BadRequest(f"不支持按 {column} 排序")
    return column


def offset_limit(params_offset: int, params_limit: int) -> tuple[str, list[Any]]:
    """返回 (SQL 片段, 参数)：`LIMIT %s OFFSET %s`。"""
    return "LIMIT %s OFFSET %s", [params_limit, params_offset]


def keyset_where(
    sort_column: str,
    cursor: Any,
    *,
    ascending: bool = True,
    allowed: Sequence[str],
) -> tuple[str, list[Any]]:
    """keyset 分页的 WHERE 片段：`AND id > %s`（升序）或 `AND id < %s`。

    cursor 为 None 时返回空片段。调用方负责 ORDER BY 同一列。
    """
    validate_sort_column(sort_column, allowed)
    if cursor is None:
        return "", []
    operator = ">" if ascending else "<"
    return f" AND {sort_column} {operator} %s", [cursor]


def order_by(sort_column: str, *, ascending: bool = True, allowed: Sequence[str]) -> str:
    validate_sort_column(sort_column, allowed)
    return f"ORDER BY {sort_column} {'ASC' if ascending else 'DESC'}"
