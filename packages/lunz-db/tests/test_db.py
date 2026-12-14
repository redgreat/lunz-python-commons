"""lunz-db 真实库测试：连接池、迁移、乐观锁、procrastinate 端到端。

全部用 pgserver 起的真实 PostgreSQL 16 验证，不用 Docker。
"""

from __future__ import annotations

import asyncio
import textwrap
from pathlib import Path

import psycopg
import pytest
from lunz.core.errors import NotFound
from lunz.db import create_pool, probe_pool, upgrade_on_startup
from lunz.db.migrate import MigrationError
from lunz.db.optimistic import VersionConflict, ensure_exists, update_with_version

pytestmark = pytest.mark.asyncio

UPDATE_SQL = "UPDATE items SET version = version + 1 WHERE id = %s AND version = %s AND deleted IS FALSE RETURNING *"


def write_migrations(root: Path, revisions: dict[str, tuple[str | None, str]]) -> Path:
    """生成最小迁移目录：env.py + versions/<rev>_<name>.py。"""
    migrations = root / "migrations"
    versions = migrations / "versions"
    versions.mkdir(parents=True)
    (migrations / "env.py").write_text(
        "from lunz.db.migrate import env_main\nenv_main()\n",
        encoding="utf-8",
    )
    template = (
        '"""test revision"""\n'
        "from alembic import op\n\n"
        'revision = "{rev}"\n'
        "down_revision = {down!r}\n"
        "branch_labels = None\n"
        "depends_on = None\n\n\n"
        "def upgrade() -> None:\n"
        "{body}\n\n\n"
        "def downgrade() -> None:\n"
        "    pass\n"
    )
    for rev, (down, body) in revisions.items():
        indented = textwrap.indent(textwrap.dedent(body).rstrip(), "    ")
        (versions / f"{rev}_rev.py").write_text(
            template.format(rev=rev, down=down, body=indented),
            encoding="utf-8",
        )
    return migrations


async def test_pool_probe(pg_dsn: str) -> None:
    pool = create_pool(pg_dsn, min_size=1, max_size=2)
    try:
        ok, reason = await probe_pool(pool)
        assert ok, reason
    finally:
        await pool.close()


async def test_probe_bad_dsn() -> None:
    pool = create_pool("postgresql://127.0.0.1:1/nope", min_size=0, max_size=1, timeout=1.0)
    try:
        ok, _ = await probe_pool(pool, timeout=1.0)
        assert not ok
    finally:
        await pool.close()


async def test_upgrade_creates_tables(pg_dsn: str, tmp_path: Path) -> None:
    migrations = write_migrations(
        tmp_path,
        {
            "0001": (None, 'op.execute("CREATE TABLE t1 (id int PRIMARY KEY)")\n'),
            "0002": ("0001", 'op.execute("ALTER TABLE t1 ADD COLUMN name text")'),
        },
    )
    report = await upgrade_on_startup(pg_dsn, script_location=migrations)
    assert report.applied
    assert "0002" in report.revisions_after

    conn = await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True)
    try:
        cursor = await conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 't1' ORDER BY ordinal_position"
        )
        cols = [row[0] for row in await cursor.fetchall()]
        assert cols == ["id", "name"]
    finally:
        await conn.close()


async def test_upgrade_idempotent(pg_dsn: str, tmp_path: Path) -> None:
    migrations = write_migrations(tmp_path, {"0001": (None, 'op.execute("CREATE TABLE t1 (id int PRIMARY KEY)")\n')})
    first = await upgrade_on_startup(pg_dsn, script_location=migrations)
    second = await upgrade_on_startup(pg_dsn, script_location=migrations)
    assert first.applied
    assert not second.applied


async def test_auto_migrate_off_fails_when_behind(pg_dsn: str, tmp_path: Path) -> None:
    migrations = write_migrations(tmp_path, {"0001": (None, 'op.execute("CREATE TABLE t1 (id int PRIMARY KEY)")\n')})
    with pytest.raises(MigrationError, match="auto_migrate"):
        await upgrade_on_startup(pg_dsn, script_location=migrations, auto_migrate=False)


async def test_db_ahead_of_code_rejected(pg_dsn: str, tmp_path: Path) -> None:
    migrations = write_migrations(
        tmp_path,
        {
            "0001": (None, 'op.execute("CREATE TABLE t1 (id int PRIMARY KEY)")\n'),
            "0002": ("0001", 'op.execute("SELECT 1")'),
        },
    )
    await upgrade_on_startup(pg_dsn, script_location=migrations)
    # 代码回滚到只有 0001：库里 0002 成为未知 revision
    migrations2 = write_migrations(
        tmp_path / "older", {"0001": (None, 'op.execute("CREATE TABLE t1 (id int PRIMARY KEY)")\n')}
    )
    with pytest.raises(MigrationError, match="高于当前代码"):
        await upgrade_on_startup(pg_dsn, script_location=migrations2)


async def test_procrastinate_branch_migrates(pg_dsn: str, tmp_path: Path) -> None:
    """env 引入 procrastinate 分支后，upgrade heads 同时建业务表与 procrastinate_* 表。"""
    pytest.importorskip("procrastinate")
    migrations = write_migrations(tmp_path, {"0001": (None, 'op.execute("CREATE TABLE t1 (id int PRIMARY KEY)")\n')})
    report = await upgrade_on_startup(pg_dsn, script_location=migrations)
    assert len(report.revisions_after) >= 2  # 业务 head + procrastinate head
    conn = await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True)
    try:
        cursor = await conn.execute("SELECT to_regclass('procrastinate_jobs')")
        row = await cursor.fetchone()
        assert row[0] == "procrastinate_jobs"
    finally:
        await conn.close()


async def test_defer_in_conn_and_worker_executes(pg_dsn: str, tmp_path: Path) -> None:
    """端到端：同事务 INSERT 入队的 job，被真实 procrastinate worker 执行。"""
    pytest.importorskip("procrastinate")
    from lunz.db.jobs import create_job_app, defer_in_conn

    migrations = write_migrations(
        tmp_path, {"0001": (None, 'op.execute("CREATE TABLE biz (id int PRIMARY KEY, note text)")\n')}
    )
    await upgrade_on_startup(pg_dsn, script_location=migrations)

    app = create_job_app(dsn=pg_dsn)
    done = asyncio.Event()

    @app.task(name="test_task", queue="default")
    async def test_task(note: str) -> None:
        done.note = note  # type: ignore[attr-defined]
        done.set()

    # 业务事务：写业务行 + 同事务入队
    conn = await psycopg.AsyncConnection.connect(pg_dsn)
    try:
        async with conn.transaction():
            await conn.execute("INSERT INTO biz (id, note) VALUES (1, 'hello')")
            job_id = await defer_in_conn(conn, "test_task", args={"note": "hello"})
            assert job_id > 0
    finally:
        await conn.close()

    async with app.open_async():
        worker_task = asyncio.create_task(app.run_worker_async(queues=["default"], install_signal_handlers=False))
        try:
            await asyncio.wait_for(done.wait(), timeout=20)
            assert getattr(done, "note", None) == "hello"
        finally:
            worker_task.cancel()
            try:
                await worker_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass


async def test_update_with_version(pg_dsn: str) -> None:
    conn = await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True)
    try:
        await conn.execute(
            "CREATE TABLE items (id text PRIMARY KEY, version int NOT NULL DEFAULT 0,"
            " deleted boolean NOT NULL DEFAULT false)"
        )
        await conn.execute("INSERT INTO items (id) VALUES ('x')")
        row = await update_with_version(
            conn,
            UPDATE_SQL,
            ("x", 0),
        )
        assert row is not None
        with pytest.raises(VersionConflict):
            await update_with_version(
                conn,
                UPDATE_SQL,
                ("x", 0),
            )
    finally:
        await conn.close()


async def test_ensure_exists(pg_dsn: str) -> None:
    conn = await psycopg.AsyncConnection.connect(pg_dsn, autocommit=True)
    try:
        await conn.execute("CREATE TABLE items (id text PRIMARY KEY, deleted boolean NOT NULL DEFAULT false)")
        await conn.execute("INSERT INTO items (id) VALUES ('x')")
        await ensure_exists(conn, "items", "x")
        with pytest.raises(NotFound):
            await ensure_exists(conn, "items", "missing")
    finally:
        await conn.close()


class TestToSyncDsn:
    def test_url_passthrough(self) -> None:
        from lunz.db.migrate import to_sync_dsn

        assert to_sync_dsn("postgresql+psycopg://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
        assert to_sync_dsn("postgresql://u:p@h/db").startswith("postgresql+psycopg://")
        assert to_sync_dsn("postgres://u:p@h/db").startswith("postgresql+psycopg://")

    def test_keyword_conninfo_with_special_password(self) -> None:
        from lunz.db.migrate import to_sync_dsn

        url = to_sync_dsn("host=pg.example.com port=5432 user=user_gw password='sCg(V+M8EG' dbname=aigateway")
        assert url.startswith("postgresql+psycopg://user_gw:")
        assert "pg.example.com:5432/aigateway" in url
        # 密码被编码且能还原
        from sqlalchemy.engine import make_url

        parsed = make_url(url)
        assert parsed.password == "sCg(V+M8EG"
        assert parsed.host == "pg.example.com"
        assert parsed.database == "aigateway"

    def test_percent_escaped_in_config(self) -> None:
        """含编码字符的 URL 写进 Alembic Config 不炸，读回一致。"""
        from lunz.db.migrate import make_alembic_config, to_sync_dsn

        url = to_sync_dsn("host=h user=u password='a(b)c' dbname=d")
        cfg = make_alembic_config("db/migrations", url)
        from sqlalchemy.engine import make_url

        assert make_url(cfg.get_main_option("sqlalchemy.url")).password == "a(b)c"
