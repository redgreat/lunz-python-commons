"""请求级上下文（contextvars）：request_id / trace_id / staff_id / operator。

由入口中间件写入，日志、审计、错误体自动读取；跨线程 / 协程安全。
"""

from __future__ import annotations

from contextvars import ContextVar

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
staff_id_var: ContextVar[str | None] = ContextVar("staff_id", default=None)
operator_var: ContextVar[str | None] = ContextVar("operator", default=None)


def get_request_id() -> str | None:
    return request_id_var.get()


def set_request_id(value: str | None) -> None:
    request_id_var.set(value)


def get_trace_id() -> str | None:
    return trace_id_var.get()


def set_trace_id(value: str | None) -> None:
    trace_id_var.set(value)


def get_staff_id() -> str | None:
    return staff_id_var.get()


def set_staff_id(value: str | None) -> None:
    staff_id_var.set(value)


def get_operator() -> str | None:
    return operator_var.get()


def set_operator(value: str | None) -> None:
    operator_var.set(value)


def snapshot() -> dict[str, str]:
    """当前非空上下文字段，用于日志注入与审计。"""
    out: dict[str, str] = {}
    for key, var in (
        ("request_id", request_id_var),
        ("trace_id", trace_id_var),
        ("staff_id", staff_id_var),
        ("operator", operator_var),
    ):
        value = var.get()
        if value:
            out[key] = value
    return out
