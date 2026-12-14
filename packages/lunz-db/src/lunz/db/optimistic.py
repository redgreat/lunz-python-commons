"""乐观锁更新助手：`UPDATE ... WHERE id AND version`，0 行命中抛 VERSION_CONFLICT / NOT_FOUND。"""

from __future__ import annotations

from typing import Any

import psycopg
from lunz.core.errors import ApiError, NotFound


class VersionConflict(ApiError):
    status_code = 409
    code = "VERSION_CONFLICT"
    default_message = "数据已被他人修改，请刷新后重试"


async def update_with_version(
    conn: psycopg.AsyncConnection,
    sql: str,
    params: list[Any] | tuple[Any, ...],
    *,
    not_found_message: str = "资源不存在",
) -> Any:
    """执行带 version 条件的 UPDATE。

    约定：sql 必须含 `WHERE id = %s AND version = %s AND deleted IS FALSE` 之类的限定
    并以 `RETURNING *`（或部分列）结尾；params 末两位必须是 (id, version)。

    - 命中 1 行：返回该行（version 已 +1，由 SQL 内 `version = version + 1` 完成）；
    - 命中 0 行：无法区分「不存在」与「版本冲突」，抛 VersionConflict，
      调用方如需区分先查一次存在性。

    返回行的形态取决于连接的 row_factory（dict_row / tuple）。
    """
    cursor = await conn.execute(sql, params)
    row = await cursor.fetchone()
    if row is None:
        raise VersionConflict()
    return row


async def ensure_exists(
    conn: psycopg.AsyncConnection,
    table: str,
    row_id: str,
    *,
    id_column: str = "id",
) -> None:
    """存在性检查（白名单表名，禁止外部输入直接传入）。"""
    cursor = await conn.execute(
        f"SELECT 1 FROM {table} WHERE {id_column} = %s AND deleted IS FALSE",  # noqa: S608 - 表名受控
        (row_id,),
    )
    if await cursor.fetchone() is None:
        raise NotFound()
