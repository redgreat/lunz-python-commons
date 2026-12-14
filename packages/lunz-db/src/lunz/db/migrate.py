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
- pg_advisory_lock 保证多副本只有一个执行迁移，其余等待后发现已最新直接继续；
- 迁移只 upgrade，从不 downgrade；库版本高于代码（存在代码不知道的 revision）时拒绝启动；
- auto_migrate=False 时只做版本校验，不执行 DDL；
- 任何失败抛 MigrationError，由调用方决定退出进程。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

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


def to_sync_dsn(dsn: str) -> str:
    """psycopg 连接串转 SQLAlchemy 同步 URL（Alembic 用同步引擎）。

    支持三种输入：postgresql:// URL、postgres:// URL、keyword/value conninfo
    （host=... user=...）。keyword 形式用 psycopg 自己的解析器拆开，
    再由 SQLAlchemy URL.create 重组——密码里的特殊字符（()+%@ 等）自动编码。
    """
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
    url = URL.create(
        "postgresql+psycopg",
        username=parts.get("user"),
        password=parts.get("password"),
        host=parts.get("host"),
        port=int(parts["port"]) if parts.get("port") else None,
        database=parts.get("dbname"),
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


async def _current_revisions(conn: psycopg.AsyncConnection) -> list[str]:
    try:
        cursor = await conn.execute("SELECT version_num FROM alembic_version")
        rows = await cursor.fetchall()
        return sorted(row["version_num"] if isinstance(row, dict) else row[0] for row in rows)
    except psycopg.errors.UndefinedTable:
        return []


def _run_upgrade(cfg: Config) -> None:
    command.upgrade(cfg, "heads")


async def upgrade_on_startup(
    dsn: str,
    *,
    script_location: str | Path,
    lock_key: int = ADVISORY_LOCK_KEY_DEFAULT,
    auto_migrate: bool = True,
) -> MigrationReport:
    """启动自动迁移主流程。失败抛 MigrationError。"""
    script_location = Path(script_location)
    if not script_location.exists():
        raise MigrationError(f"迁移目录不存在：{script_location}")

    all_revs, heads = script_revisions(script_location)
    if not heads:
        raise MigrationError(f"迁移目录 {script_location} 内没有任何 revision")

    try:
        conn = await psycopg.AsyncConnection.connect(dsn, autocommit=True)
    except (psycopg.Error, OSError) as exc:
        raise MigrationError(f"数据库连接失败：{type(exc).__name__}") from exc

    try:
        await conn.execute("SET lock_timeout = '10s'")
        await conn.execute("SELECT pg_advisory_lock(%s)", (lock_key,))
        try:
            before = await _current_revisions(conn)
            unknown = [rev for rev in before if rev not in all_revs]
            if unknown:
                raise MigrationError(
                    f"数据库版本（{', '.join(unknown)}）高于当前代码，拒绝启动；请升级镜像或回滚代码部署"
                )

            applied = False
            if auto_migrate and sorted(before) != sorted(heads):
                cfg = make_alembic_config(script_location, to_sync_dsn(dsn))
                logger.info("db.migrate 开始升级：%s -> %s", before or ["<empty>"], heads)
                try:
                    await asyncio.to_thread(_run_upgrade, cfg)
                except Exception as exc:  # noqa: BLE001 - alembic 异常类型多，统一包装
                    raise MigrationError(f"迁移执行失败：{type(exc).__name__}: {exc}") from exc
                applied = True
            elif not auto_migrate and sorted(before) != sorted(heads):
                raise MigrationError(
                    f"auto_migrate=false 且数据库版本（{before or ['<empty>']}）落后于代码（{heads}），"
                    "请先人工执行 alembic upgrade heads"
                )

            after = await _current_revisions(conn)
            unknown_after = [rev for rev in after if rev not in all_revs]
            if unknown_after:
                raise MigrationError(f"数据库存在代码不知道的 revision：{', '.join(unknown_after)}")
            if sorted(after) != sorted(heads):
                raise MigrationError(f"迁移后版本（{after}）仍不等于代码 heads（{heads}）")
            return MigrationReport(applied=applied, revisions_before=before, revisions_after=after, heads=heads)
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (lock_key,))
    finally:
        await conn.close()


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
