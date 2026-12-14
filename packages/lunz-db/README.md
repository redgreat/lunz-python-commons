# lunz-db

数据库：psycopg 连接池、Alembic 启动自动迁移、分页与乐观锁助手、procrastinate 集成

导入名：`lunz.db`。设计见网关仓 `ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 计划模块

- `pool.py`：`AsyncConnectionPool` lifespan
- `migrate.py`：`upgrade_on_startup()`（advisory lock、lock_timeout、只升级不降级、版本校验）
- `alembic_env.py`：供业务仓 `env.py` 复用的标准配置
- `paging.py`：offset / keyset 分页
- `optimistic.py`：乐观锁更新助手
- `jobs.py`（`[jobs]`）：procrastinate `App` 工厂（复用 psycopg 连接池）
- `testing.py`（`[test]`）：testcontainers 夹具
