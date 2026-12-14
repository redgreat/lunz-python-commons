"""错误契约：所有业务错误以 {"error": {"code", "message", "details"}} 返回。

规则（见网关仓 docs/Python公共包与SDK规划.md §2.5）：
- 码值 UPPER_SNAKE_CASE，发布后不改含义、不复用；
- 通用码在本模块定义，领域码由各服务定义子类；
- message 为中文可读文案，调用方只按 code 分支。
"""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """可对外返回的业务错误基类。子类只声明 status_code / code / 默认 message。"""

    status_code: int = 400
    code: str = "BAD_REQUEST"
    default_message: str = "请求无效"

    def __init__(self, message: str | None = None, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message or self.default_message)
        self.message = message or self.default_message
        self.details = details or {}

    def to_body(self, *, request_id: str | None = None) -> dict[str, Any]:
        error: dict[str, Any] = {"code": self.code, "message": self.message, "details": self.details}
        if request_id:
            error["request_id"] = request_id
        return {"error": error}


class BadRequest(ApiError):
    status_code = 400
    code = "BAD_REQUEST"
    default_message = "请求格式错误"


class Unauthenticated(ApiError):
    status_code = 401
    code = "UNAUTHENTICATED"
    default_message = "未登录或令牌无效"


class Forbidden(ApiError):
    status_code = 403
    code = "FORBIDDEN"
    default_message = "无权限执行此操作"


class NotFound(ApiError):
    status_code = 404
    code = "NOT_FOUND"
    default_message = "资源不存在"


class Conflict(ApiError):
    status_code = 409
    code = "CONFLICT"
    default_message = "当前状态不允许此操作"


class PayloadTooLarge(ApiError):
    status_code = 413
    code = "PAYLOAD_TOO_LARGE"
    default_message = "请求体或文件超出限制"


class ValidationFailed(ApiError):
    """字段校验失败；details.fields 为 {字段名: 原因}。"""

    status_code = 422
    code = "VALIDATION_FAILED"
    default_message = "请求字段校验失败"

    def __init__(
        self,
        message: str | None = None,
        *,
        fields: dict[str, str] | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        merged = dict(details or {})
        if fields:
            merged["fields"] = fields
        super().__init__(message, details=merged)


class RateLimited(ApiError):
    status_code = 429
    code = "RATE_LIMITED"
    default_message = "请求过于频繁，请稍后重试"

    def __init__(
        self,
        message: str | None = None,
        *,
        retry_after: float | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        merged = dict(details or {})
        if retry_after is not None:
            merged["retry_after"] = retry_after
        super().__init__(message, details=merged)
        self.retry_after = retry_after


class InternalError(ApiError):
    status_code = 500
    code = "INTERNAL_ERROR"
    default_message = "服务内部错误"


class UpstreamError(ApiError):
    """依赖的外部服务返回错误（非超时、非不可用）。"""

    status_code = 502
    code = "UPSTREAM_ERROR"
    default_message = "依赖的外部服务返回错误"


class DependencyUnavailable(ApiError):
    """数据库 / Redis / 用户中心等依赖不可用。"""

    status_code = 503
    code = "DEPENDENCY_UNAVAILABLE"
    default_message = "依赖服务不可用，请稍后重试"


class UpstreamTimeout(ApiError):
    status_code = 504
    code = "UPSTREAM_TIMEOUT"
    default_message = "依赖的外部服务响应超时"
