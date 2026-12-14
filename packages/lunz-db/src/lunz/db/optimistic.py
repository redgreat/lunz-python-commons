"""乐观锁更新助手：`UPDATE ... WHERE id AND version`，0 行命中抛 VERSION_CONFLICT / NOT_FOUND。

方言差异：PG 走 `UPDATE ... RETURNING` 一把梭；MySQL 无 UPDATE RETURNING，
用 `mysql_update_with_version`（UPDATE 看 rowcount + SELECT 取行，须在同事务内，
且连接需 CLIENT_FOUND_ROWS —— `create_mysql_pool` 已默认开启）。
"""

from __future__ import annotations

from typing import Any, Protocol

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


class MysqlCursor(Protocol):
    """asyncmy 游标协议（结构化类型，避免直接依赖驱动类型标注）。"""

    rowcount: int

    async def execute(self, sql: str, params: Any) -> Any: ...  # noqa: ANN401

    async def fetchone(self) -> Any: ...  # noqa: ANN401


async def mysql_update_with_version(
    cur: MysqlCursor,
    sql: str,
    params: tuple[object, ...] | list[object],
    *,
    select_sql: str,
    select_params: tuple[object, ...] | list[object],
) -> object:
    """MySQL 乐观锁更新：UPDATE 命中 0 行抛 VersionConflict，否则 SELECT 返回新行。

    - cur：asyncmy 游标（`async with conn.cursor() as cur`），DictCursor 时返回 dict；
    - sql：UPDATE 语句，WHERE 须含 id/version 限定（不带 RETURNING）；
    - select_sql/select_params：取回更新后行的 SELECT（同事务内读已提交视图一致）。

    rowcount 语义依赖 CLIENT_FOUND_ROWS（匹配行数而非变更行数），
    用 `create_mysql_pool` 创建的连接已默认开启；自建连接需自行注意。
    """
    await cur.execute(sql, params)
    if cur.rowcount == 0:
        raise VersionConflict()
    await cur.execute(select_sql, select_params)
    row = await cur.fetchone()
    if row is None:  # 理论上不该发生：同事务内刚更新的行
        raise VersionConflict()
    return row
