"""服务间 HMAC-SHA256 签名：与 Java AiHmacSigner 字节级兼容。

契约（两侧一致）：
- 签名串按 \\n 连接：key_id、METHOD（大写）、path、timestamp、nonce、user_id、body_sha256_hex；
- 空请求体按空字节取 sha256；
- user_name 非 ASCII 按 quote(safe="") 百分号编码传输；
- 签名 = HMAC-SHA256(secret, canonical) 小写十六进制。
"""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from collections.abc import Awaitable, Callable
from urllib.parse import quote, unquote

SCHEME = "SAI-HMAC-SHA256"
HEADER_AUTH = "X-SAI-Auth"
HEADER_KEY_ID = "X-SAI-Key-Id"
HEADER_TIMESTAMP = "X-SAI-Timestamp"
HEADER_NONCE = "X-SAI-Nonce"
HEADER_SIGNATURE = "X-SAI-Signature"
HEADER_USER_ID = "X-SAI-User-Id"
HEADER_USER_NAME = "X-SAI-User-Name"

DEFAULT_TOLERANCE_SECONDS = 300


def sha256_hex(body: bytes | None) -> str:
    """请求体 SHA-256 hex。空体按空字节计算（与 Java/Python 两侧对齐）。"""
    return hashlib.sha256(body or b"").hexdigest()


def canonical_string(
    key_id: str,
    method: str,
    path: str,
    timestamp: str,
    nonce: str,
    user_id: str | None,
    body: bytes | None,
) -> str:
    return "\n".join(
        [
            key_id,
            (method or "").upper(),
            path or "",
            timestamp,
            nonce,
            user_id or "",
            sha256_hex(body),
        ]
    )


def sign(secret: str, canonical: str) -> str:
    return hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def sign_headers(
    secret: str,
    key_id: str,
    method: str,
    path: str,
    body: bytes | None = None,
    user_id: str | None = None,
    user_name: str | None = None,
    *,
    timestamp: str | None = None,
    nonce: str | None = None,
) -> dict[str, str]:
    """出站签名头。timestamp/nonce 可注入（测试用）。"""
    ts = timestamp or str(int(time.time()))
    nc = nonce or uuid.uuid4().hex
    canonical = canonical_string(key_id, method, path, ts, nc, user_id, body)
    headers = {
        HEADER_AUTH: SCHEME,
        HEADER_KEY_ID: key_id,
        HEADER_TIMESTAMP: ts,
        HEADER_NONCE: nc,
        HEADER_SIGNATURE: sign(secret, canonical),
    }
    if user_id:
        headers[HEADER_USER_ID] = user_id
        if user_name:
            headers[HEADER_USER_NAME] = quote(user_name, safe="")
    return headers


def url_decode_user_name(value: str | None) -> str:
    if not value:
        return ""
    return unquote(value)


class SignatureError(Exception):
    """验签失败。reason 供内部日志；对外统一 401 不说原因。"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def verify_headers(
    secret: str,
    headers: dict[str, str],
    method: str,
    path: str,
    body: bytes | None = None,
    *,
    tolerance_seconds: int = DEFAULT_TOLERANCE_SECONDS,
    now: float | None = None,
    nonce_seen: Callable[[str, str], Awaitable[bool]] | None = None,
) -> dict[str, str]:
    """验签。通过返回上下文字典（key_id/user_id/user_name/nonce/timestamp）。

    - headers 键大小写不敏感；
    - 时间戳偏差超过 tolerance 拒绝（防重放窗口）；
    - nonce_seen：可选回调 (key_id, nonce) -> bool，已见过返回 True 则拒绝；
      防重放存储由调用方实现（redis 或 pg，见本包 nonce.py）。
    """
    lowered = {key.lower(): value for key, value in headers.items()}

    def need(name: str) -> str:
        value = lowered.get(name.lower(), "")
        if not value:
            raise SignatureError(f"missing header {name}")
        return value

    if lowered.get(HEADER_AUTH.lower()) != SCHEME:
        raise SignatureError("scheme mismatch")
    key_id = need(HEADER_KEY_ID)
    timestamp = need(HEADER_TIMESTAMP)
    nonce = need(HEADER_NONCE)
    signature = need(HEADER_SIGNATURE)

    try:
        ts_value = int(timestamp)
    except ValueError as exc:
        raise SignatureError("bad timestamp") from exc
    current = time.time() if now is None else now
    if abs(current - ts_value) > tolerance_seconds:
        raise SignatureError("timestamp out of window")

    if nonce_seen is not None and nonce_seen(key_id, nonce):
        raise SignatureError("nonce replay")

    user_id = lowered.get(HEADER_USER_ID.lower(), "")
    canonical = canonical_string(key_id, method, path, timestamp, nonce, user_id or None, body)
    expected = sign(secret, canonical)
    if not hmac.compare_digest(expected, signature.lower()):
        raise SignatureError("signature mismatch")

    return {
        "key_id": key_id,
        "user_id": user_id,
        "user_name": url_decode_user_name(lowered.get(HEADER_USER_NAME.lower())),
        "nonce": nonce,
        "timestamp": timestamp,
    }
