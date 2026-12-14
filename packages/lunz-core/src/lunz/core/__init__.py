"""通用基础：错误契约与通用错误码、请求上下文、时间、脱敏、入参上限、UUIDv7。"""

from __future__ import annotations

from lunz.core import context, masking, timeutil
from lunz.core.codes import GENERIC_CODES, assert_code_registry, is_valid_code
from lunz.core.errors import (
    ApiError,
    BadRequest,
    Conflict,
    DependencyUnavailable,
    Forbidden,
    InternalError,
    NotFound,
    PayloadTooLarge,
    RateLimited,
    Unauthenticated,
    UpstreamError,
    UpstreamTimeout,
    ValidationFailed,
)
from lunz.core.ids import new_uuid7
from lunz.core.limits import validate_payload

__all__ = [
    "GENERIC_CODES",
    "ApiError",
    "BadRequest",
    "Conflict",
    "DependencyUnavailable",
    "Forbidden",
    "InternalError",
    "NotFound",
    "PayloadTooLarge",
    "RateLimited",
    "Unauthenticated",
    "UpstreamError",
    "UpstreamTimeout",
    "ValidationFailed",
    "assert_code_registry",
    "context",
    "is_valid_code",
    "masking",
    "new_uuid7",
    "timeutil",
    "validate_payload",
]
