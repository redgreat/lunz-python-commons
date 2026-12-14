"""httpx 异常到统一错误契约的转换，以及 Java 侧错误体的兼容解析。"""

from __future__ import annotations

from typing import Any

import httpx
from lunz.core.errors import (
    ApiError,
    DependencyUnavailable,
    UpstreamError,
    UpstreamTimeout,
)


def translate_httpx_error(exc: Exception, *, service: str = "外部服务") -> ApiError:
    """把 httpx 异常映射为 lunz 错误契约。"""
    if isinstance(exc, httpx.TimeoutException):
        return UpstreamTimeout(f"调用{service}超时")
    if isinstance(exc, httpx.TransportError):
        return DependencyUnavailable(f"调用{service}失败：{type(exc).__name__}")
    return UpstreamError(f"调用{service}异常：{type(exc).__name__}")


def translate_response_error(response: httpx.Response, *, service: str = "外部服务") -> ApiError:
    """非 2xx 响应映射为 UpstreamError，details 带状态码。"""
    if response.status_code in (502, 503, 504):
        error: ApiError = DependencyUnavailable(f"{service}暂不可用（HTTP {response.status_code}）")
    elif response.status_code == 408:
        error = UpstreamTimeout(f"{service}响应超时")
    else:
        error = UpstreamError(f"{service}返回错误（HTTP {response.status_code}）")
    error.details["upstream_status"] = response.status_code
    return error


def parse_java_error_body(body: dict[str, Any]) -> tuple[str, str]:
    """解析 Java 侧（lunz-kernel 风格）错误体，返回 (raw_code, message)。

    兼容常见形态：`{"code": 40001, "message": ...}` / `{"errorCode": "X", "errorMessage": ...}` /
    已是本契约的 `{"error": {...}}`。拿不到码值时返回空串，调用方映射为 UPSTREAM_ERROR。
    """
    if "error" in body and isinstance(body["error"], dict):
        inner = body["error"]
        return str(inner.get("code") or ""), str(inner.get("message") or "")
    for code_key in ("errorCode", "error_code", "code"):
        if code_key in body:
            message = body.get("errorMessage") or body.get("error_message") or body.get("message") or ""
            return str(body[code_key]), str(message)
    return "", str(body.get("message") or "")
