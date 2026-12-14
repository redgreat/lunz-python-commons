"""psycopg 异步连接池：统一创建、健康探测、lifespan 管理。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from lunz.core.errors import DependencyUnavailable
from psycopg.rows import class_row, dict_row
from psycopg_pool import AsyncConnectionPool

# dict 行连接的泛型别名：业务侧类型标注用，运行时与普通连接相同
DictConnection = psycopg.AsyncConnection[dict[str, Any]]
DictPool = AsyncConnectionPool[DictConnection]


def create_pool(
    dsn: str,
    *,
    min_size: int = 1,
    max_size: int = 8,
    open_pool: bool = True,
    timeout: float = 10.0,
) -> DictPool:
    """创建异步连接池。默认 dict_row；repository 可按需 class_row。

    注意：池本身不校验连通性，首次取连接时才连接；启动时用 `probe_pool` 探测。
    """
    kwargs: dict[str, Any] = {
        "conninfo": dsn,
        "min_size": min_size,
        "max_size": max_size,
        "timeout": timeout,
        "kwargs": {"row_factory": dict_row, "autocommit": False},
    }
    if not open_pool:
        kwargs["open"] = False
    # open=True 走默认（构造时不在此显式传参，避免 psycopg_pool 弃用告警；首次取连接时打开）
    import typing

    return typing.cast(DictPool, AsyncConnectionPool(**kwargs))


async def probe_pool(pool: AsyncConnectionPool, *, timeout: float = 3.0) -> tuple[bool, str]:  # noqa: ASYNC109
    """就绪探测：能取到连接并 SELECT 1 则就绪。"""
    try:
        async with pool.connection() as conn:
            await conn.execute("SELECT 1")
        return True, ""
    except (psycopg.Error, TimeoutError, OSError) as exc:
        return False, f"{type(exc).__name__}"


@asynccontextmanager
async def lifespan_pool(pool: AsyncConnectionPool) -> AsyncIterator[AsyncConnectionPool]:
    """FastAPI lifespan 用：进入时打开、退出时关闭。"""
    await pool.open()
    try:
        yield pool
    finally:
        await pool.close()


def dependency_unavailable(exc: Exception) -> DependencyUnavailable:
    return DependencyUnavailable(f"数据库不可用：{type(exc).__name__}")


__all__ = ["create_pool", "lifespan_pool", "probe_pool", "dependency_unavailable", "class_row", "dict_row"]
