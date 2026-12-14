"""脱敏：手机号 / 微信 / 密钥 / 错误信息。日志与对外响应落库前必须经过这里。"""

from __future__ import annotations

import re

# 常见密钥形态：sk- 前缀（≥12 位）、JWT（三段 base64url）、Bearer 值
_SK_PATTERN = re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b")
_JWT_PATTERN = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}\b")
_BEARER_PATTERN = re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}")

DEFAULT_REDACTION_LIMIT = 2000


def mask_mobile(raw: str | None) -> str | None:
    """138****5678；不足 7 位整体打码。"""
    if not raw or not raw.strip():
        return raw
    text = raw.strip()
    if len(text) < 7:
        return "****"
    return text[:3] + "****" + text[-4:]


def mask_wechat(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return raw
    text = raw.strip()
    if len(text) <= 2:
        return "**"
    return text[:2] + "***"


def mask_secret(raw: str | None, *, keep: int = 4) -> str | None:
    """密钥类：保留后 keep 位用于核对，如 ****abcd。"""
    if not raw:
        return raw
    text = raw.strip()
    if len(text) <= keep:
        return "****"
    return "****" + text[-keep:]


def redact(text: str, *, limit: int = DEFAULT_REDACTION_LIMIT) -> str:
    """替换文本中的密钥形态并截断到 limit 字符。"""
    out = _JWT_PATTERN.sub("***jwt***", text)
    out = _SK_PATTERN.sub("***sk***", out)
    out = _BEARER_PATTERN.sub("Bearer ***", out)
    if len(out) > limit:
        out = out[:limit] + f"…(truncated {len(text) - limit})"
    return out


def redact_error_message(message: str | None, *, limit: int = DEFAULT_REDACTION_LIMIT) -> str:
    """错误信息落库 / 对外前的统一处理：脱敏 + 截断 + 空值兜底。"""
    if not message:
        return ""
    return redact(message.strip(), limit=limit)
