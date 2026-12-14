"""日志初始化：`configure_logging()` 安装 JSON 格式化与非阻塞队列监听。

约定：
- 应用启动时调用一次；库代码不配置 logging。
- 运行日志走 stdout，由 K8s 节点采集（SLS 等），不在应用里直传；
  只有不能丢的业务事件才走 `[sls]` 直传处理器。
"""

from __future__ import annotations

import logging
import logging.handlers
import queue
import sys
from typing import Any

from lunz.logging.json_format import JsonFormatter

_listener: logging.handlers.QueueListener | None = None


def configure_logging(
    *,
    level: str = "INFO",
    service: str = "",
    environment: str = "",
    json_output: bool = True,
    non_blocking: bool = True,
    extra_handlers: list[logging.Handler] | None = None,
) -> logging.Handler:
    """初始化根日志。返回底层流处理器（测试可直接读取）。"""
    global _listener
    if _listener is not None:
        _listener.stop()
        _listener = None

    stream_handler = logging.StreamHandler(sys.stdout)
    formatter: logging.Formatter
    if json_output:
        formatter = JsonFormatter(service=service, environment=environment)
    else:
        formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    stream_handler.setFormatter(formatter)

    handlers: list[logging.Handler] = [stream_handler, *(extra_handlers or [])]

    root = logging.getLogger()
    for old in list(root.handlers):
        root.removeHandler(old)
    root.setLevel(level.upper())

    if non_blocking:
        log_queue: queue.Queue[logging.LogRecord] = queue.Queue(-1)
        queue_handler = logging.handlers.QueueHandler(log_queue)
        root.addHandler(queue_handler)
        _listener = logging.handlers.QueueListener(log_queue, *handlers, respect_handler_level=True)
        _listener.start()
    else:
        for handler in handlers:
            root.addHandler(handler)
    return stream_handler


def stop_logging() -> None:
    """进程退出前冲刷队列。"""
    global _listener
    if _listener is not None:
        _listener.stop()
        _listener = None


def extra_fields(record_factory_kwargs: dict[str, Any], **fields: Any) -> dict[str, Any]:
    """logging 调用辅助：`logger.info("msg", extra=extra_fields({}, key=value))`。"""
    return {"extra_fields": fields}
