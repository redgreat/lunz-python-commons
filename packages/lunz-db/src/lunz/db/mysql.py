"""MySQL 连接池：asyncmy 封装，与 PG 池同形的使用模式（创建/探测/lifespan）。

定位：PostgreSQL 是一等公民；本模块为选择 MySQL 的服务提供对等的连接设施。
不统一两库的连接 API（psycopg `conn.execute()` 与 asyncmy 游标模式差异太大，
假统一必漏）：MySQL 侧仓储按 asyncmy 习惯写——

    async with pool.acquire() as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT ... WHERE id = %s", (row_id,))
            row = await cur.fetchone()   # dict（池默认 DictCursor）

与 PG 侧对齐的约定：
- 占位符同为 `%s`，手写 SQL 参数写法一致；
- 池默认 dict 行（DictCursor）、autocommit 关闭（显式事务）；
- 默认开启 CLIENT_FOUND_ROWS：UPDATE 的 rowcount 返回「匹配行数」而非「变更行数」，
  否则乐观锁 `WHERE id AND version` 在无字段实际变化时 rowcount=0 会误判冲突。

依赖：`pip install lunz-db[mysql]`（asyncmy 运行时 + pymysql 迁移用同步驱动）。

    pool = await create_mysql_pool("mysql://user:pass@host:3306/db")
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import asyncmy


def _parse_dsn(dsn: str) -> dict[str, Any]:
    """mysql://user:pass@host:3306/db?charset=utf8mb4 解析为 asyncmy 连接参数。"""
    from urllib.parse import parse_qs, unquote, urlparse

    raw = dsn
    for prefix in ("mysql+asyncmy://", "mysql+pymysql://", "mysql+mysqldb://", "mysql://"):
        if raw.startswith(prefix):
            raw = raw[len(prefix) :]
            break
    parsed = urlparse(f"mysql://{raw}")
    params: dict[str, Any] = {
        "host": parsed.hostname or "127.0.0.1",
        "port": parsed.port or 3306,
        "database": (parsed.path or "/").lstrip("/") or None,
    }
    if parsed.username:
        params["user"] = unquote(parsed.username)
    if parsed.password:
        params["password"] = unquote(parsed.password)
    for key, values in parse_qs(parsed.query).items():
        if key in ("charset", "sql_mode"):
            params[key] = values[0]
    return params


async def create_mysql_pool(
    dsn: str | None = None,
    *,
    host: str | None = None,
    port: int = 3306,
    user: str | None = None,
    password: str | None = None,
    db: str | None = None,
    min_size: int = 0,
    max_size: int = 8,
    charset: str = "utf8mb4",
    pool_recycle: int = 3600,
    connect_timeout: float = 10.0,
) -> asyncmy.Pool:
    """创建 asyncmy 连接池（asyncmy.create_pool 本身是协程，必须 await）。

    与 PG 侧 `create_pool` 的差异：asyncmy 建池即按 minsize 建连，无法同步返回
    ——这是驱动差异，不做假同步包装。**注意**：minsize>=1 时建池就会真实连接，
    数据库不可达将直接抛错；为了「建池不炸、probe 判就绪」的启动模式（与 PG 对齐），
    默认 min_size=0 惰性建连，连接按需增长到 max_size。

    - 默认 `DictCursor`：`fetchone/fetchall` 返回 dict；
    - 默认 `autocommit=False`：与 PG 池一致，仓储层显式事务；
    - 默认 CLIENT_FOUND_ROWS：乐观锁 rowcount 语义正确（见模块 docstring）。
    """
    try:
        import asyncmy
        from asyncmy.cursors import DictCursor
    except ImportError as exc:
        raise RuntimeError("缺少 asyncmy：请安装 lunz-db[mysql]") from exc

    params: dict[str, Any] = _parse_dsn(dsn) if dsn else {}
    if host is not None:
        params["host"] = host
    if user is not None:
        params["user"] = user
    if password is not None:
        params["password"] = password
    if db is not None:
        params["database"] = db
    params.setdefault("port", port)
    params.setdefault("charset", charset)

    from pymysql.constants import CLIENT

    return await asyncmy.create_pool(
        minsize=min_size,
        maxsize=max_size,
        pool_recycle=pool_recycle,
        cursor_cls=DictCursor,
        autocommit=False,
        client_flag=CLIENT.FOUND_ROWS,
        connect_timeout=connect_timeout,
        **params,
    )


async def probe_mysql_pool(pool: asyncmy.Pool, *, timeout: float = 3.0) -> tuple[bool, str]:  # noqa: ASYNC109
    """就绪探测：能取到连接并 SELECT 1 则就绪。"""
    try:
        async with pool.acquire() as conn, conn.cursor() as cur:
            await cur.execute("SELECT 1")
        return True, ""
    except Exception as exc:  # noqa: BLE001 - 探测场景必须吞所有驱动异常
        return False, f"{type(exc).__name__}"


@asynccontextmanager
async def lifespan_mysql_pool(pool: asyncmy.Pool) -> AsyncIterator[asyncmy.Pool]:
    """FastAPI lifespan 用：退出时关闭池（asyncmy 池创建即打开，无需 open）。"""
    try:
        yield pool
    finally:
        pool.close()
        await pool.wait_closed()


__all__ = [
    "create_mysql_pool",
    "lifespan_mysql_pool",
    "probe_mysql_pool",
]
