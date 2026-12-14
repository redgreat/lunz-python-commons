"""通用错误码注册表：格式校验与重复检测，供服务侧单测复用。

用法：
    # 服务侧 app/error_codes.py
    CHANNEL_NOT_VERIFIED = ("CHANNEL_NOT_VERIFIED", 409, "渠道未通过测连")
    # 服务侧测试
    def test_error_codes_valid() -> None:
        assert_code_registry(vars(app.error_codes))
"""

from __future__ import annotations

import re
from typing import Any

CODE_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
CODE_MAX_LENGTH = 64

GENERIC_CODES: dict[str, tuple[int, str]] = {
    "BAD_REQUEST": (400, "请求格式错误"),
    "UNAUTHENTICATED": (401, "未登录或令牌无效"),
    "FORBIDDEN": (403, "无权限执行此操作"),
    "NOT_FOUND": (404, "资源不存在"),
    "CONFLICT": (409, "状态冲突或版本不一致"),
    "PAYLOAD_TOO_LARGE": (413, "请求体或文件超出限制"),
    "VALIDATION_FAILED": (422, "字段校验失败"),
    "RATE_LIMITED": (429, "请求过于频繁"),
    "INTERNAL_ERROR": (500, "服务内部错误"),
    "UPSTREAM_ERROR": (502, "依赖的外部服务返回错误"),
    "DEPENDENCY_UNAVAILABLE": (503, "依赖服务不可用"),
    "UPSTREAM_TIMEOUT": (504, "依赖的外部服务响应超时"),
}


def is_valid_code(code: str) -> bool:
    """码值是否满足 UPPER_SNAKE_CASE 且不超过 64 字符。"""
    return bool(CODE_PATTERN.match(code))


def assert_code_registry(namespace: dict[str, Any]) -> None:
    """校验一个模块命名空间内的错误码登记。

    约定登记形式：`NAME = ("SOME_CODE", 409, "含义")`。
    检查：格式合法、HTTP 状态为 4xx/5xx、码值无重复、含义非空。
    发现非法时抛 AssertionError，供 pytest 直接断言。
    """
    seen: dict[str, str] = {}
    errors: list[str] = []
    for name, value in namespace.items():
        if name.startswith("_") or not isinstance(value, tuple) or len(value) != 3:
            continue
        code, status, meaning = value
        if not isinstance(code, str) or not is_valid_code(code):
            errors.append(f"{name}: 码值 {code!r} 不是合法的 UPPER_SNAKE_CASE")
        if not isinstance(status, int) or not (400 <= status < 600):
            errors.append(f"{name}: HTTP 状态 {status!r} 应在 400~599")
        if not isinstance(meaning, str) or not meaning.strip():
            errors.append(f"{name}: 含义为空")
        elif code in seen:
            errors.append(f"{name}: 码值 {code} 与 {seen[code]} 重复")
        else:
            seen[code] = name
    if errors:
        raise AssertionError("错误码登记非法：\n" + "\n".join(errors))
