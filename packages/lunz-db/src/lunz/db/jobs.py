"""procrastinate 集成：App 工厂与事务内入队。

同事务入队的原理：procrastinate_jobs 表上有 INSERT 触发器自动 pg_notify，
所以业务事务里直接 INSERT 即可——notify 在事务提交时才发出，天然正确。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import psycopg


def create_job_app(*, dsn: str | None = None, pool: Any = None, import_paths: list[str] | None = None) -> Any:
    """创建 procrastinate App。

    - dsn：独立连接串（connector 自建连接池）；
    - pool：复用 lunz.db.create_pool 创建的连接池（省一份连接）；
    - import_paths：任务模块导入路径，worker 启动时扫描 @app.task。
    """
    from procrastinate import App, PsycopgConnector

    if pool is not None:
        connector = PsycopgConnector(pool_factory=lambda **kwargs: pool)
    elif dsn:
        # connector 内部会占位传 conninfo，直接再传 conninfo 键会冲突；
        # 这里把连接串拆成独立参数。
        from psycopg.conninfo import conninfo_to_dict

        connector = PsycopgConnector(kwargs=conninfo_to_dict(dsn))
    else:
        raise ValueError("dsn 与 pool 必传其一")
    return App(connector=connector, import_paths=import_paths or [])


async def defer_in_conn(
    conn: psycopg.AsyncConnection,
    task_name: str,
    *,
    queue: str = "default",
    args: dict[str, Any] | None = None,
    lock: str | None = None,
    queueing_lock: str | None = None,
    scheduled_at: datetime | None = None,
    priority: int = 0,
) -> int:
    """在既有事务（连接）里入队任务，返回 job id。

    - lock：同 lock 的未完成任务串行执行；
    - queueing_lock：同 queueing_lock 的待执行任务全库去重（重复入队返回已有 job id）。
    """
    cursor = await conn.execute(
        """
        INSERT INTO procrastinate_jobs (queue_name, task_name, priority, lock, queueing_lock, args, scheduled_at)
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s)
        ON CONFLICT DO NOTHING
        RETURNING id
        """,
        (queue, task_name, priority, lock, queueing_lock, json.dumps(args or {}), scheduled_at),
    )
    row = await cursor.fetchone()
    if row is not None:
        return int(row[0])
    # queueing_lock 冲突：返回已存在的待执行 job id
    cursor = await conn.execute(
        """
        SELECT id FROM procrastinate_jobs
        WHERE queueing_lock = %s AND status = 'todo'
        ORDER BY id LIMIT 1
        """,
        (queueing_lock,),
    )
    row = await cursor.fetchone()
    return int(row[0]) if row else -1


__all__ = ["create_job_app", "defer_in_conn"]
