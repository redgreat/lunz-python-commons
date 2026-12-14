"""数据库方言：屏蔽 PostgreSQL 与 MySQL 的 SQL 差异。

定位：**PostgreSQL 是一等公民**（连接池/迁移/任务队列/测试夹具全量支持）；
MySQL 覆盖连接池、迁移、分页、乐观锁与 upsert，procrastinate 任务队列与
pgserver 测试夹具属 PG 专属，MySQL 服务需另行选型。

用法：

    from lunz.db.dialects import POSTGRES, MYSQL, get_dialect

    dialect = get_dialect("mysql")            # 或从 DSN 推断
    sql = dialect.upsert_sql("t", ["id", "name"], key_columns=["id"])

占位符：psycopg 与 asyncmy/pymysql 都是 `%s`（pyformat 风格），
所以仓储层手写 SQL 的参数写法两库一致；真正不同的是 upsert、
RETURNING、标识符引号与 DDL 类型（迁移文件本身按库手写，不在此处抽象）。
"""

from __future__ import annotations

from typing import ClassVar


class DialectError(ValueError):
    """方言不支持的操作或不认识的方言名。"""


class Dialect:
    """数据库方言基类。实例为单例（POSTGRES / MYSQL），仅承载 SQL 生成逻辑，无状态。"""

    name: ClassVar[str] = ""
    #: UPDATE/INSERT ... RETURNING 支持与否（MySQL 8 不支持 UPDATE RETURNING）
    supports_returning: ClassVar[bool] = False
    #: 标识符引号字符
    ident_quote: ClassVar[str] = '"'

    def quote_ident(self, ident: str) -> str:
        """标识符加引号。白名单场景用；用户输入本就不该进 SQL 标识符。"""
        quote = self.ident_quote
        return quote + ident.replace(quote, quote + quote) + quote

    def upsert_sql(
        self,
        table: str,
        columns: list[str],
        *,
        key_columns: list[str],
        update_columns: list[str] | None = None,
    ) -> str:
        """生成 upsert 语句（`%s` 占位符按 columns 顺序）。

        - PostgreSQL：`ON CONFLICT (keys) DO UPDATE SET col = excluded.col`
        - MySQL：`ON DUPLICATE KEY UPDATE col = VALUES(col)`（VALUES() 形式：
          8.0.20+ 有弃用告警但 5.7/8.x/MariaDB 全兼容；别名形式 MariaDB 不支持）

        update_columns 为 None 时更新除 key 外全部列；传空列表表示冲突时什么都不做
        （PG `DO NOTHING` / MySQL 用 `id = id` 空操作兜底）。
        """
        raise NotImplementedError

    # -- 迁移锁 ------------------------------------------------------------

    def lock_acquire_sql(self) -> str:
        """获取迁移 advisory 锁的 SQL（一个 `%s` 参数：PG int key / MySQL str name）。"""
        raise NotImplementedError

    def lock_release_sql(self) -> str:
        raise NotImplementedError

    def lock_key_param(self, lock_key: int) -> object:
        """锁参数形态：PG 用 int key，MySQL 用字符串名。"""
        return lock_key

    def session_setup_sql(self) -> list[str]:
        """加锁前会话级设置（如 PG lock_timeout）。无则空列表。"""
        return []


class PostgresDialect(Dialect):
    name = "postgres"
    supports_returning = True
    ident_quote = '"'

    def upsert_sql(
        self,
        table: str,
        columns: list[str],
        *,
        key_columns: list[str],
        update_columns: list[str] | None = None,
    ) -> str:
        cols = ", ".join(columns)
        placeholders = ", ".join(["%s"] * len(columns))
        keys = ", ".join(key_columns)
        if update_columns is None:
            update_columns = [c for c in columns if c not in key_columns]
        base = f"INSERT INTO {table} ({cols}) VALUES ({placeholders})"  # noqa: S608 - 表名/列名白名单受控
        if not update_columns:
            return f"{base} ON CONFLICT ({keys}) DO NOTHING"  # noqa: S608
        assignments = ", ".join(f"{c} = excluded.{c}" for c in update_columns)
        return f"{base} ON CONFLICT ({keys}) DO UPDATE SET {assignments}"

    def lock_acquire_sql(self) -> str:
        return "SELECT pg_advisory_lock(%s)"

    def lock_release_sql(self) -> str:
        return "SELECT pg_advisory_unlock(%s)"

    def session_setup_sql(self) -> list[str]:
        return ["SET lock_timeout = '10s'"]


class MysqlDialect(Dialect):
    name = "mysql"
    supports_returning = False
    ident_quote = "`"

    def upsert_sql(
        self,
        table: str,
        columns: list[str],
        *,
        key_columns: list[str],
        update_columns: list[str] | None = None,
    ) -> str:
        cols = ", ".join(columns)
        placeholders = ", ".join(["%s"] * len(columns))
        if update_columns is None:
            update_columns = [c for c in columns if c not in key_columns]
        base = f"INSERT INTO {table} ({cols}) VALUES ({placeholders})"  # noqa: S608 - 表名/列名白名单受控
        if not update_columns:
            # MySQL 没有 DO NOTHING：用主键自赋值空操作（依赖首个 key 列）
            first_key = key_columns[0]
            return f"{base} ON DUPLICATE KEY UPDATE {first_key} = {first_key}"
        assignments = ", ".join(f"{c} = VALUES({c})" for c in update_columns)
        return f"{base} ON DUPLICATE KEY UPDATE {assignments}"

    def lock_acquire_sql(self) -> str:
        # GET_LOCK(name, timeout_seconds)：返回 1 成功；调用方超时由 migrate 层控制
        return "SELECT GET_LOCK(%s, 15)"

    def lock_release_sql(self) -> str:
        return "SELECT RELEASE_LOCK(%s)"

    def lock_key_param(self, lock_key: int) -> object:
        return f"lunz-migration-{lock_key}"


POSTGRES = PostgresDialect()
MYSQL = MysqlDialect()

_REGISTRY: dict[str, Dialect] = {
    "postgres": POSTGRES,
    "postgresql": POSTGRES,
    "pg": POSTGRES,
    "mysql": MYSQL,
    "mariadb": MYSQL,
}


def get_dialect(name_or_dsn: str | Dialect) -> Dialect:
    """按名称或 DSN 推断方言。

    名称：`postgres`/`postgresql`/`pg`/`mysql`/`mariadb`（大小写不敏感）。
    DSN：`postgresql://...`、`mysql://...`、`mysql+asyncmy://...` 按 scheme；
    psycopg keyword 形式（`host=... dbname=...`）没有方言线索，判为 PG。
    传入 Dialect 实例原样返回。
    """
    if isinstance(name_or_dsn, Dialect):
        return name_or_dsn
    raw = name_or_dsn.strip()
    lowered = raw.lower()
    if lowered in _REGISTRY:
        return _REGISTRY[lowered]
    scheme = lowered.split("://", 1)[0] if "://" in lowered else ""
    if scheme:
        # mysql+asyncmy / postgresql+psycopg 取 + 前段
        base = scheme.split("+", 1)[0]
        if base in _REGISTRY:
            return _REGISTRY[base]
        raise DialectError(f"不认识的 DSN scheme：{scheme}（支持 postgres/mysql）")
    if "=" in raw:
        return POSTGRES  # psycopg keyword conninfo 只存在于 PG 生态
    raise DialectError(f"无法从 {raw!r} 推断数据库方言")


__all__ = [
    "MYSQL",
    "POSTGRES",
    "Dialect",
    "DialectError",
    "MysqlDialect",
    "PostgresDialect",
    "get_dialect",
]
