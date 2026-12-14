"""方言层单测：SQL 生成、方言推断、MySQL DSN 转换、MySQL 乐观锁（mock 游标）。

MySQL 连接池的真实库行为依赖 asyncmy——能装上就做 import/参数级冒烟，
没有 MySQL 服务端可连，SQL 正确性由生成器单测保证。
"""

from __future__ import annotations

import pytest
from lunz.db.dialects import MYSQL, POSTGRES, DialectError, get_dialect
from lunz.db.migrate import to_sync_dsn
from lunz.db.mysql import _parse_dsn
from lunz.db.optimistic import VersionConflict, mysql_update_with_version

pytestmark = pytest.mark.asyncio


class TestGetDialect:
    def test_by_name(self) -> None:
        assert get_dialect("postgres") is POSTGRES
        assert get_dialect("PG") is POSTGRES
        assert get_dialect("mysql") is MYSQL
        assert get_dialect("mariadb") is MYSQL

    def test_by_dsn_scheme(self) -> None:
        assert get_dialect("postgresql://u@h/db") is POSTGRES
        assert get_dialect("postgres://u@h/db") is POSTGRES
        assert get_dialect("mysql://u@h/db") is MYSQL
        assert get_dialect("mysql+asyncmy://u@h/db") is MYSQL

    def test_keyword_conninfo_is_postgres(self) -> None:
        assert get_dialect("host=h dbname=d user=u") is POSTGRES

    def test_unknown_raises(self) -> None:
        with pytest.raises(DialectError):
            get_dialect("oracle://u@h/db")
        with pytest.raises(DialectError):
            get_dialect("sqlite")


class TestUpsertSql:
    def test_pg_upsert(self) -> None:
        sql = POSTGRES.upsert_sql("sys_settings", ["setting_key", "setting_value"], key_columns=["setting_key"])
        assert sql == (
            "INSERT INTO sys_settings (setting_key, setting_value) VALUES (%s, %s) "
            "ON CONFLICT (setting_key) DO UPDATE SET setting_value = excluded.setting_value"
        )

    def test_pg_do_nothing(self) -> None:
        sql = POSTGRES.upsert_sql("t", ["id"], key_columns=["id"], update_columns=[])
        assert sql.endswith("DO NOTHING")

    def test_mysql_upsert(self) -> None:
        sql = MYSQL.upsert_sql("sys_settings", ["setting_key", "setting_value"], key_columns=["setting_key"])
        assert sql == (
            "INSERT INTO sys_settings (setting_key, setting_value) VALUES (%s, %s) "
            "ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value)"
        )

    def test_mysql_do_nothing_fallback(self) -> None:
        sql = MYSQL.upsert_sql("t", ["id", "v"], key_columns=["id"], update_columns=[])
        assert sql.endswith("ON DUPLICATE KEY UPDATE id = id")

    def test_composite_key(self) -> None:
        sql = POSTGRES.upsert_sql("t", ["a", "b", "v"], key_columns=["a", "b"])
        assert "ON CONFLICT (a, b)" in sql


class TestQuoteIdent:
    def test_pg_double_quote(self) -> None:
        assert POSTGRES.quote_ident("table") == '"table"'
        assert POSTGRES.quote_ident('we"ird') == '"we""ird"'

    def test_mysql_backtick(self) -> None:
        assert MYSQL.quote_ident("table") == "`table`"
        assert MYSQL.quote_ident("we`ird") == "`we``ird`"


class TestSyncDsnMysql:
    def test_mysql_url_rewrite(self) -> None:
        assert to_sync_dsn("mysql://u:p@h:3306/db") == "mysql+pymysql://u:p@h:3306/db"

    def test_asyncmy_rewrite(self) -> None:
        assert to_sync_dsn("mysql+asyncmy://u:p@h/db") == "mysql+pymysql://u:p@h/db"

    def test_pymysql_passthrough(self) -> None:
        assert to_sync_dsn("mysql+pymysql://u:p@h/db") == "mysql+pymysql://u:p@h/db"


class TestParseMysqlDsn:
    def test_full_url(self) -> None:
        params = _parse_dsn("mysql://user:pass@host:3307/mydb?charset=utf8mb4")
        assert params["host"] == "host"
        assert params["port"] == 3307
        assert params["user"] == "user"
        assert params["password"] == "pass"
        assert params["database"] == "mydb"
        assert params["charset"] == "utf8mb4"

    def test_urlencoded_password(self) -> None:
        params = _parse_dsn("mysql://u:p%40ss%23@h/db")
        assert params["password"] == "p@ss#"

    def test_defaults(self) -> None:
        params = _parse_dsn("mysql://h/db")
        assert params["port"] == 3306


class FakeCursor:
    """asyncmy 游标最小仿真：rowcount/fetchone 可控。"""

    def __init__(self, rowcount: int, row: object = None) -> None:
        self.rowcount = rowcount
        self._row = row
        self.executed: list[tuple[str, object]] = []

    async def execute(self, sql: str, params: object) -> None:
        self.executed.append((sql, params))

    async def fetchone(self) -> object:
        return self._row


class TestMysqlOptimistic:
    async def test_rowcount_zero_conflict(self) -> None:
        cur = FakeCursor(rowcount=0)
        with pytest.raises(VersionConflict):
            await mysql_update_with_version(
                cur,
                "UPDATE t SET v=v+1 WHERE id=%s AND version=%s",
                (1, 3),
                select_sql="SELECT * FROM t WHERE id=%s",
                select_params=(1,),
            )

    async def test_success_selects_row(self) -> None:
        row = {"id": 1, "version": 4}
        cur = FakeCursor(rowcount=1, row=row)
        result = await mysql_update_with_version(
            cur,
            "UPDATE t SET v=v+1 WHERE id=%s AND version=%s",
            (1, 3),
            select_sql="SELECT * FROM t WHERE id=%s",
            select_params=(1,),
        )
        assert result == row
        assert cur.executed[1][0].startswith("SELECT")

    async def test_row_missing_after_update_conflict(self) -> None:
        cur = FakeCursor(rowcount=1, row=None)
        with pytest.raises(VersionConflict):
            await mysql_update_with_version(cur, "UPDATE t SET v=v+1", (), select_sql="SELECT 1", select_params=())


class TestMysqlPoolSmoke:
    async def test_create_pool_returns_pool(self) -> None:
        """能创建池对象即可（惰性/连接失败不等价于 API 错误）；无服务端只验证对象形态。"""
        pytest.importorskip("asyncmy")
        from lunz.db.mysql import create_mysql_pool, probe_mysql_pool

        pool = await create_mysql_pool(
            "mysql://root:root@127.0.0.1:1/none", min_size=0, max_size=2, connect_timeout=1.0
        )
        try:
            ok, reason = await probe_mysql_pool(pool, timeout=1.0)
            assert not ok  # 127.0.0.1:1 无服务端，探测必失败但不应抛异常
            assert reason
        finally:
            pool.close()
            await pool.wait_closed()

    async def test_missing_driver_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import sys

        monkeypatch.setitem(sys.modules, "asyncmy", None)
        from lunz.db.mysql import create_mysql_pool

        with pytest.raises((RuntimeError, ImportError, TypeError)):
            await create_mysql_pool("mysql://u@h/db")
