"""测试夹具：基于 pgserver 的真实 PostgreSQL（无需 Docker）。

用法（服务侧 conftest.py）：

    from lunz.db.testing import PgTestServer

    @pytest.fixture(scope="session")
    def pg_server(tmp_path_factory):
        server = PgTestServer(tmp_path_factory.mktemp("pgdata"))
        yield server
        server.close()

    @pytest.fixture()
    async def pg_dsn(pg_server):
        dsn = await pg_server.fresh_database()
        yield dsn
        await pg_server.drop_database(dsn)

注意 Windows：psycopg 异步需要 SelectorEventLoop，conftest 顶部设置：
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import psycopg


class PgTestServer:
    """pgserver 包装：每个测试一个独立数据库。"""

    def __init__(self, data_dir: str | Path) -> None:
        import pgserver

        get_server = pgserver.get_server  # type: ignore[attr-defined]

        self._server = get_server(str(data_dir))
        self._base_uri = self._server.get_uri()

    @property
    def base_uri(self) -> str:
        return self._base_uri

    def dsn_for(self, database: str) -> str:
        return re.sub(r"/[^/]+$", f"/{database}", self._base_uri)

    async def fresh_database(self, prefix: str = "testdb") -> str:
        name = f"{prefix}_{uuid.uuid4().hex[:12]}"
        conn = await psycopg.AsyncConnection.connect(self._base_uri, autocommit=True)
        try:
            await conn.execute(f'CREATE DATABASE "{name}"')
        finally:
            await conn.close()
        return self.dsn_for(name)

    async def drop_database(self, dsn: str) -> None:
        name = dsn.rsplit("/", 1)[-1].split("?")[0]
        if not re.fullmatch(r"[a-zA-Z0-9_]+", name):
            return
        conn = await psycopg.AsyncConnection.connect(self._base_uri, autocommit=True)
        try:
            await conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid()",
                (name,),
            )
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        finally:
            await conn.close()

    def close(self) -> None:
        import contextlib

        with contextlib.suppress(Exception):  # 清理失败不影响测试结果
            self._server.cleanup()


__all__ = ["PgTestServer"]
