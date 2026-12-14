"""请求上下文中间件：request_id 生成 / 透传、上下文字段写入、访问日志。"""

from __future__ import annotations

import logging
import time
import uuid as stdlib_uuid
from collections.abc import Awaitable, Callable

from lunz.core import context, new_uuid7
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger("lunz.fastapi.access")

REQUEST_ID_HEADER = "X-Request-Id"
_TRACEPARENT_LEN = 55


def _valid_request_id(value: str) -> bool:
    if not 8 <= len(value) <= 64:
        return False
    try:
        stdlib_uuid.UUID(value)
        return True
    except ValueError:
        return value.replace("-", "").replace("_", "").isalnum()


class RequestContextMiddleware(BaseHTTPMiddleware):
    """读取或生成 X-Request-Id，写入上下文，回写响应头，打访问日志（不含 body）。"""

    async def dispatch(self, request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if incoming and _valid_request_id(incoming) else new_uuid7()
        traceparent = request.headers.get("traceparent", "")
        trace_id = ""
        if len(traceparent) == _TRACEPARENT_LEN and traceparent[2:3] == "-":
            trace_id = traceparent.split("-")[1]

        context.set_request_id(request_id)
        context.set_trace_id(trace_id or None)
        # staff_id / operator 由认证依赖写入，这里清空避免跨请求残留
        context.set_staff_id(None)
        context.set_operator(None)

        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        response.headers[REQUEST_ID_HEADER] = request_id
        if not request.url.path.startswith(("/health", "/ready", "/metrics")):
            logger.info(
                "http.access %s %s %s",
                request.method,
                request.url.path,
                response.status_code,
                extra={
                    "extra_fields": {
                        "elapsed_ms": elapsed_ms,
                        "status": response.status_code,
                        "client": request.client.host if request.client else "",
                    }
                },
            )
        return response
