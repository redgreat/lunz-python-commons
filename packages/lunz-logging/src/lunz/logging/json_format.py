"""JSON 日志格式化：单行 JSON，自动注入 service / request_id / trace_id / staff_id / operator。"""

from __future__ import annotations

import json
import logging
import traceback
from typing import Any

from lunz.core import context, masking, timeutil


class JsonFormatter(logging.Formatter):
    """单行 JSON；message 经脱敏截断，异常带堆栈。"""

    def __init__(self, *, service: str = "", environment: str = "", redact_limit: int = 2000) -> None:
        super().__init__()
        self.service = service
        self.environment = environment
        self.redact_limit = redact_limit

    def format(self, record: logging.LogRecord) -> str:
        message = masking.redact(record.getMessage(), limit=self.redact_limit)
        payload: dict[str, Any] = {
            "ts": timeutil.isoformat(timeutil.utcnow()),
            "level": record.levelname,
            "logger": record.name,
            "message": message,
        }
        if self.service:
            payload["service"] = self.service
        if self.environment:
            payload["env"] = self.environment
        payload.update(context.snapshot())
        for key, value in getattr(record, "extra_fields", {}).items():
            if key not in payload:
                payload[key] = value
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = masking.redact(
                "".join(traceback.format_exception(*record.exc_info)).strip(),
                limit=self.redact_limit * 2,
            )
        return json.dumps(payload, ensure_ascii=False, default=str)
