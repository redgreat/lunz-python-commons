# 变更记录

## 0.1.0（未发布）

- 初始化包骨架
- 新增数据库方言层 `lunz.db.dialects`：PostgreSQL 全量支持、MySQL 覆盖连接池/迁移/分页/乐观锁/upsert
  （`POSTGRES`/`MYSQL`/`get_dialect`、`upsert_sql`、标识符引号、迁移锁 SQL）
- 新增 `lunz.db.mysql`：asyncmy 连接池（DictCursor 默认、CLIENT_FOUND_ROWS 默认开启、
  min_size=0 惰性建连对齐 PG probe 模式）、`probe_mysql_pool`、`lifespan_mysql_pool`；
  可选依赖 `lunz-db[mysql]`（asyncmy + PyMySQL）
- `upgrade_on_startup` 方言化：MySQL 走 `GET_LOCK` 迁移锁，`dialect` 参数缺省按 DSN 推断；
  锁与版本检查改在同步线程内经 SQLAlchemy 引擎执行，两库同一流程
- `to_sync_dsn` 支持 MySQL URL 改写为 mysql+pymysql 同步驱动
- `optimistic` 新增 `mysql_update_with_version`（无 RETURNING 的 UPDATE+SELECT 两段式乐观锁）
- `Dialect`/`DialectError`/`get_dialect`/`mysql_update_with_version` 顶层导出
