"""lunz-db 测试基础设施：真实 PostgreSQL（pgserver，无需 Docker）。"""

from __future__ import annotations

import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import pytest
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
