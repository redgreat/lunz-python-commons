"""数据库设施：psycopg 连接池、Alembic 启动自动迁移、分页 / 乐观锁助手、procrastinate 集成、测试夹具。"""

from __future__ import annotations

from lunz.db.dialects import MYSQL, POSTGRES, Dialect, DialectError, get_dialect
from lunz.db.migrate import MigrationError, MigrationReport, upgrade_on_startup
from lunz.db.optimistic import VersionConflict, mysql_update_with_version, update_with_version
from lunz.db.paging import keyset_where, offset_limit, order_by
from lunz.db.pool import DictConnection, DictPool, create_pool, probe_pool

__all__ = [
    "MigrationError",
    "MigrationReport",
    "VersionConflict",
    "MYSQL",
    "POSTGRES",
    "Dialect",
    "DialectError",
    "DictConnection",
    "DictPool",
    "create_pool",
    "get_dialect",
    "keyset_where",
    "mysql_update_with_version",
    "offset_limit",
    "order_by",
    "probe_pool",
    "update_with_version",
    "upgrade_on_startup",
]
