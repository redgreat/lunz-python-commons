"""Alembic 启动自动迁移：advisory lock 单实例执行、只升级、版本校验、失败即退出。

用法（服务侧）：

    # db/migrations/env.py —— 一行复用标准 env
    from lunz.db.migrate import env_main
    env_main()

    # app/main.py —— lifespan 中、对外服务前
    report = await upgrade_on_startup(
        settings.database.dsn,
        script_location=Path("db/migrations"),
        lock_key=settings.database.migration_lock_key,
        auto_migrate=settings.database.auto_migrate,
    )

行为（对应公共包文档 §4.3）：
- advisory lock 保证多副本只有一个执行迁移，其余等待后发现已最新直接继续
  （PostgreSQL `pg_advisory_lock`；MySQL `GET_LOCK` —— 同为会话级互斥语义）；
- 迁移只 upgrade，从不 downgrade；库版本高于代码（存在代码不知道的 revision）时拒绝启动；
- auto_migrate=False 时只做版本校验，不执行 DDL；
- 任何失败抛 MigrationError，由调用方决定退出进程。

方言：`dialect` 缺省按 DSN scheme 推断（postgres/mysql）。锁与版本检查在同步
线程内经 SQLAlchemy 引擎执行——两种库走同一套流程，差异收敛到 Dialect。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.engine import Connection

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from lunz.db.dialects import Dialect, get_dialect

logger = logging.getLogger("lunz.db.migrate")

ADVISORY_LOCK_KEY_DEFAULT = 727001


class MigrationError(RuntimeError):
    """迁移执行或版本校验失败：进程应退出，不得降级启动。"""


@dataclass
class MigrationReport:
    applied: bool
    revisions_before: list[str] = field(default_factory=list)
    revisions_after: list[str] = field(default_factory=list)
    heads: list[str] = field(default_factory=list)


def to_sync_dsn(dsn: str, dialect: Dialect | None = None) -> str:
    """运行时连接串转 SQLAlchemy 同步 URL（Alembic 用同步引擎）。

    PostgreSQL 支持三种输入：postgresql:// URL、postgres:// URL、keyword/value
    conninfo（host=... user=...）；keyword 形式用 psycopg 自己的解析器拆开，
    再由 SQLAlchemy URL.create 重组——密码里的特殊字符（()+%@ 等）自动编码。
    同步驱动同为 psycopg3（一个包同步异步皆可）。

    MySQL 接受 mysql:// / mysql+pymysql:// / mysql+asyncmy://，统一改写为
    同步驱动 mysql+pymysql://（迁移不跑在事件循环里，无需异步驱动）。
    """
    if dialect is None:
        dialect = get_dialect(dsn)
    if dialect.name == "mysql":
        for prefix in ("mysql+asyncmy://", "mysql+mysqldb://"):
            if dsn.startswith(prefix):
                return "mysql+pymysql://" + dsn[len(prefix) :]
        if dsn.startswith("mysql://"):
            return "mysql+pymysql://" + dsn[len("mysql://") :]
        return dsn  # 已是 mysql+pymysql:// 或其它形态，交给 SQLAlchemy 校验
    if dsn.startswith("postgresql+psycopg://"):
        return dsn
    if dsn.startswith("postgresql://"):
        return "postgresql+psycopg://" + dsn[len("postgresql://") :]
    if dsn.startswith("postgres://"):
        return "postgresql+psycopg://" + dsn[len("postgres://") :]
    if "=" not in dsn:
        return dsn  # 已经是 URL 但 Scheme 不在白名单，原样交给 SQLAlchemy 报错
    from psycopg.conninfo import conninfo_to_dict
    from sqlalchemy.engine import URL

    parts = conninfo_to_dict(dsn)

    def as_str(value: object) -> str | None:
        return None if value is None else str(value)

    url = URL.create(
        "postgresql+psycopg",
        username=as_str(parts.get("user")),
        password=as_str(parts.get("password")),
        host=as_str(parts.get("host")),
        port=int(str(parts["port"])) if parts.get("port") else None,
        database=as_str(parts.get("dbname")),
    )
    return url.render_as_string(hide_password=False)


def make_alembic_config(script_location: str | Path, sync_dsn: str) -> Config:
    """创建 Alembic 配置；version_locations 在构造时就必须含 procrastinate 分支

    （ScriptDirectory 在 env.py 执行之前构造，env.py 里再设置来不及）。
    服务侧 alembic.ini 也需配置同样的 version_locations 供命令行使用。
    """
    cfg = Config()
    script_location = str(script_location)
    cfg.set_main_option("script_location", script_location)
    # configparser 插值会把 URL 编码的 %xx 当语法：写入前 %→%%，读取时自动还原
    cfg.set_main_option("sqlalchemy.url", sync_dsn.replace("%", "%%"))
    locations = [str(Path(script_location) / "versions")]
    try:
        import procrastinate.contrib.alembic  # noqa: F401

        locations.append("procrastinate.contrib.alembic:versions")
    except ImportError:
        pass
    cfg.set_main_option("version_locations", " ".join(locations))
    return cfg


def script_revisions(script_location: str | Path) -> tuple[set[str], list[str]]:
    """返回 (全部 revision 集合, heads 列表)。"""
    cfg = make_alembic_config(script_location, "postgresql+psycopg://x/x")
    script = ScriptDirectory.from_config(cfg)
    heads = sorted(script.get_heads())
    all_revs = {rev.revision for rev in script.walk_revisions()}
    return all_revs, heads


def _run_upgrade(cfg: Config) -> None:
    command.upgrade(cfg, "heads")


def _lock_sql(dialect: Dialect, lock_key: int, *, release: bool = False) -> str:
    """渲染锁 SQL：key 是 int 或派生常量字符串，内联安全（不接受任何外部输入）。"""
    if dialect.name == "mysql":
        name = f"lunz-migration-{lock_key}"
        return f"SELECT RELEASE_LOCK('{name}')" if release else f"SELECT GET_LOCK('{name}', 15)"
    return f"SELECT pg_advisory_unlock({lock_key})" if release else f"SELECT pg_advisory_lock({lock_key})"


def _current_revisions(conn: Connection) -> list[str]:
    """读 alembic_version；表不存在（空库）返回空列表。

    表存在性用 information_schema 判断（PG/MySQL 都有），避免按异常类型猜。
    """
    from sqlalchemy import text

    exists = conn.execute(
        text("SELECT table_name FROM information_schema.tables WHERE table_name = 'alembic_version'")
    ).fetchone()
    if exists is None:
        return []
    rows = conn.execute(text("SELECT version_num FROM alembic_version")).fetchall()
    return sorted(str(row[0]) for row in rows)


def _migrate_sync(cfg: Config, dialect: Dialect, lock_key: int, auto_migrate: bool) -> MigrationReport:
    """同步线程内的迁移全过程：加锁 → 版本检查 → 升级 → 校验 → 放锁。

    锁连接与 Alembic 引擎各自独立（与锁的语义不冲突：锁只是副本间互斥）。
    """
    from sqlalchemy import create_engine, text

    all_revs, heads = script_revisions(cfg.get_main_option("script_location") or "")
    url = (cfg.get_main_option("sqlalchemy.url") or "").replace("%%", "%")
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            conn = conn.execution_options(isolation_level="AUTOCOMMIT")
            for stmt in dialect.session_setup_sql():
                conn.execute(text(stmt))
            lock_cursor = conn.execute(text(_lock_sql(dialect, lock_key)))
            if dialect.name == "mysql":
                row = lock_cursor.fetchone()
                if row is None or row[0] != 1:
                    raise MigrationError("获取迁移锁失败（GET_LOCK 超时）：有其它实例正在迁移或锁未释放")
            try:
                before = _current_revisions(conn)
                unknown = [rev for rev in before if rev not in all_revs]
                if unknown:
                    raise MigrationError(
                        f"数据库版本（{', '.join(unknown)}）高于当前代码，拒绝启动；请升级镜像或回滚代码部署"
                    )

                applied = False
                if auto_migrate and sorted(before) != sorted(heads):
                    logger.info("db.migrate 开始升级：%s -> %s", before or ["<empty>"], heads)
                    try:
                        _run_upgrade(cfg)
                    except Exception as exc:  # noqa: BLE001 - alembic 异常类型多，统一包装
                        raise MigrationError(f"迁移执行失败：{type(exc).__name__}: {exc}") from exc
                    applied = True
                elif not auto_migrate and sorted(before) != sorted(heads):
                    raise MigrationError(
                        f"auto_migrate=false 且数据库版本（{before or ['<empty>']}）落后于代码（{heads}），"
                        "请先人工执行 alembic upgrade heads"
                    )

                after = _current_revisions(conn)
                unknown_after = [rev for rev in after if rev not in all_revs]
                if unknown_after:
                    raise MigrationError(f"数据库存在代码不知道的 revision：{', '.join(unknown_after)}")
                if sorted(after) != sorted(heads):
                    raise MigrationError(f"迁移后版本（{after}）仍不等于代码 heads（{heads}）")
                return MigrationReport(applied=applied, revisions_before=before, revisions_after=after, heads=heads)
            finally:
                try:
                    conn.execute(text(_lock_sql(dialect, lock_key, release=True)))
                except Exception:  # noqa: BLE001 - 放锁失败不遮蔽主异常；连接关闭即自动释放会话锁
                    logger.warning("db.migrate 释放迁移锁失败（连接关闭会自动释放）", exc_info=True)
    finally:
        engine.dispose()


async def upgrade_on_startup(
    dsn: str,
    *,
    script_location: str | Path,
    lock_key: int = ADVISORY_LOCK_KEY_DEFAULT,
    auto_migrate: bool = True,
    dialect: Dialect | str | None = None,
) -> MigrationReport:
    """启动自动迁移主流程。失败抛 MigrationError。"""
    script_location = Path(script_location)
    if not script_location.exists():
        raise MigrationError(f"迁移目录不存在：{script_location}")

    if dialect is None:
        resolved = get_dialect(dsn)
    elif isinstance(dialect, str):
        resolved = get_dialect(dialect)
    else:
        resolved = dialect

    _, heads = script_revisions(script_location)
    if not heads:
        raise MigrationError(f"迁移目录 {script_location} 内没有任何 revision")

    cfg = make_alembic_config(script_location, to_sync_dsn(dsn, resolved))
    try:
        return await asyncio.to_thread(_migrate_sync, cfg, resolved, lock_key, auto_migrate)
    except MigrationError:
        raise
    except Exception as exc:  # noqa: BLE001 - 连接失败等统一包装
        raise MigrationError(f"数据库连接失败或迁移异常：{type(exc).__name__}: {exc}") from exc


# ---------------------------------------------------------------------------
# 标准 env.py：服务侧 db/migrations/env.py 只需 `from lunz.db.migrate import env_main; env_main()`
# ---------------------------------------------------------------------------


def _include_name(name: object, type_: object, reflected: object, compare_to: object) -> bool:
    """autogenerate 时排除 procrastinate 的表（其 schema 由它自己的分支管理）。"""
    return not (type_ == "table" and name and str(name).startswith("procrastinate"))


def env_main() -> None:
    """标准 Alembic env：在线 / 离线均可。

    注意：version_locations 必须在创建 Config 时设置（`make_alembic_config` 已处理；
    命令行使用需在服务侧 alembic.ini 写 version_locations），env.py 里设置无效。
    """
    from alembic import context
    from sqlalchemy import engine_from_config, pool

    config = context.config

    def run_migrations_offline() -> None:
        context.configure(
            url=config.get_main_option("sqlalchemy.url"),
            target_metadata=None,
            literal_binds=True,
            dialect_opts={"paramstyle": "named"},
            include_name=_include_name,  # type: ignore[arg-type]
        )
        with context.begin_transaction():
            context.run_migrations()

    def run_migrations_online() -> None:
        connectable = engine_from_config(
            config.get_section(config.config_ini_section, {}),
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
        )
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=None,
                include_name=_include_name,  # type: ignore[arg-type]
            )
            with context.begin_transaction():
                context.run_migrations()
        connectable.dispose()

    if context.is_offline_mode():
        run_migrations_offline()
    else:
        run_migrations_online()


__all__ = [
    "ADVISORY_LOCK_KEY_DEFAULT",
    "MigrationError",
    "MigrationReport",
    "env_main",
    "make_alembic_config",
    "script_revisions",
    "to_sync_dsn",
    "upgrade_on_startup",
]
