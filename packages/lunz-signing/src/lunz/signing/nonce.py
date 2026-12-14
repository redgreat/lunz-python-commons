"""nonce 防重放存储：Redis（推荐）与 PostgreSQL 两种实现。"""

from __future__ import annotations

from typing import Any, Protocol


class NonceStore(Protocol):
    async def seen(self, key_id: str, nonce: str) -> bool:
        """已见过返回 True。首次见到会写入并占住 ttl。"""
        ...


class RedisNonceStore:
    """SET NX EX：原子占位，存在即重放。"""

    def __init__(self, redis: Any, *, ttl_seconds: int = 600, prefix: str = "sign:nonce:") -> None:
        self.redis = redis
        self.ttl_seconds = ttl_seconds
        self.prefix = prefix

    async def seen(self, key_id: str, nonce: str) -> bool:
        key = f"{self.prefix}{key_id}:{nonce}"
        created = await self.redis.set(key, "1", nx=True, ex=self.ttl_seconds)
        return not bool(created)


class PgNonceStore:
    """PostgreSQL 实现：表签名验签共用，靠唯一约束判重，后台任务清理过期。

    表结构（由使用方迁移创建）：
        service_nonces(key_id varchar, nonce varchar, seen_at timestamptz, PRIMARY KEY (key_id, nonce))
    """

    def __init__(self, pool: Any, *, table: str = "service_nonces") -> None:
        self.pool = pool
        self.table = table

    async def seen(self, key_id: str, nonce: str) -> bool:
        async with self.pool.connection() as conn, conn.transaction():
            sql = (
                f"INSERT INTO {self.table} (key_id, nonce, seen_at)"  # noqa: S608 - 表名来自部署配置而非用户输入
                " VALUES (%s, %s, now()) ON CONFLICT DO NOTHING RETURNING nonce"
            )
            cur = await conn.execute(sql, (key_id, nonce))
            row = await cur.fetchone()
            return row is None

    async def purge_expired(self, ttl_seconds: int = 600) -> int:
        async with self.pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                f"DELETE FROM {self.table} WHERE seen_at < now() - make_interval(secs => %s)",  # noqa: S608
                (ttl_seconds,),
            )
            return int(cur.rowcount or 0)
