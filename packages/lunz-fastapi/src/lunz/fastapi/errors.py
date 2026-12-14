"""统一错误处理：ApiError / 请求校验错误 / 未捕获异常 → 统一错误体。"""

from __future__ import annotations

import logging

from lunz.core import context
from lunz.core.errors import ApiError, InternalError

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

logger = logging.getLogger("lunz.fastapi.errors")


def _request_id() -> str | None:
    return context.get_request_id()


async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    body = exc.to_body(request_id=_request_id())
    headers: dict[str, str] = {}
    retry_after = getattr(exc, "retry_after", None)
    if retry_after is not None:
        headers["Retry-After"] = str(int(retry_after) + (1 if retry_after % 1 else 0))
    if exc.status_code >= 500:
        logger.error("api.error %s %s", exc.code, exc.message, extra={"extra_fields": {"status": exc.status_code}})
    return JSONResponse(status_code=exc.status_code, content=body, headers=headers)


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    fields: dict[str, str] = {}
    for error in exc.errors()[:20]:
        location = ".".join(str(part) for part in error["loc"] if part not in ("body", "query", "path"))
        fields[location or "?"] = str(error["msg"])
    body = {
        "error": {
            "code": "VALIDATION_FAILED",
            "message": "请求字段校验失败",
            "details": {"fields": fields},
        }
    }
    request_id = _request_id()
    if request_id:
        error_obj = body["error"]
        if isinstance(error_obj, dict):
            error_obj["request_id"] = request_id
    return JSONResponse(status_code=422, content=body)


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("api.unhandled %s %s", request.method, request.url.path)
    error = InternalError()
    return JSONResponse(status_code=500, content=error.to_body(request_id=_request_id()))


def install_error_handlers(app: FastAPI) -> None:
    """注册三类处理器；应在创建 app 后、挂路由前调用。"""
    app.add_exception_handler(ApiError, api_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, validation_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_error_handler)
