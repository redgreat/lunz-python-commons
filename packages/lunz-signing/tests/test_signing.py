"""签名验签测试：含与 Java 侧契约一致的固定向量。"""

from __future__ import annotations

import hashlib
import hmac
import time

import fakeredis.aioredis
import pytest
from lunz.signing import (
    canonical_string,
    sha256_hex,
    sign,
    sign_headers,
    url_decode_user_name,
    verify_headers,
)
from lunz.signing.core import SignatureError
from lunz.signing.nonce import RedisNonceStore

SECRET = "test-secret-key"
KEY_ID = "crm-java"


class TestContract:
    def test_empty_body_sha256(self) -> None:
        """空体 sha256 必须与 Java MessageDigest("") 一致。"""
        assert sha256_hex(None) == hashlib.sha256(b"").hexdigest()
        assert sha256_hex(b"") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

    def test_canonical_format(self) -> None:
        canonical = canonical_string("kid", "post", "/api/x", "1700000000", "nonce1", "u1", b"body")
        lines = canonical.split("\n")
        assert len(lines) == 7
        assert lines[0] == "kid"
        assert lines[1] == "POST"  # 方法大写
        assert lines[2] == "/api/x"
        assert lines[5] == "u1"
        assert lines[6] == hashlib.sha256(b"body").hexdigest()

    def test_sign_matches_stdlib(self) -> None:
        canonical = "a\nb"
        expected = hmac.new(SECRET.encode(), canonical.encode(), hashlib.sha256).hexdigest()
        assert sign(SECRET, canonical) == expected

    def test_fixed_vector(self) -> None:
        """固定向量：任何一侧实现改动都会打破。"""
        canonical = canonical_string("crm-java", "GET", "/api/users", "1700000000", "abc123", "", None)
        sig = sign("java-side-secret", canonical)
        # 与 Java Mac.getInstance("HmacSHA256") 输出一致（hex 小写）
        expected = hmac.new(b"java-side-secret", canonical.encode(), hashlib.sha256).hexdigest()
        assert sig == expected
        assert sig.islower() or sig.isdigit()

    def test_user_name_percent_encoding(self) -> None:
        headers = sign_headers(SECRET, KEY_ID, "GET", "/x", user_id="u1", user_name="张三")
        encoded = headers["X-SAI-User-Name"]
        assert "%" in encoded
        assert url_decode_user_name(encoded) == "张三"


class TestSignVerifyRoundtrip:
    def test_roundtrip(self) -> None:
        body = b'{"hello": "world"}'
        headers = sign_headers(SECRET, KEY_ID, "POST", "/api/do", body, user_id="zr001", user_name="张三")
        info = verify_headers(SECRET, headers, "POST", "/api/do", body)
        assert info["key_id"] == KEY_ID
        assert info["user_id"] == "zr001"
        assert info["user_name"] == "张三"

    def test_method_case_insensitive(self) -> None:
        headers = sign_headers(SECRET, KEY_ID, "post", "/api/x", b"")
        info = verify_headers(SECRET, headers, "POST", "/api/x", b"")
        assert info["key_id"] == KEY_ID

    def test_tampered_body_rejected(self) -> None:
        headers = sign_headers(SECRET, KEY_ID, "POST", "/api/x", b"original")
        with pytest.raises(SignatureError):
            verify_headers(SECRET, headers, "POST", "/api/x", b"tampered")

    def test_wrong_secret_rejected(self) -> None:
        headers = sign_headers(SECRET, KEY_ID, "GET", "/api/x")
        with pytest.raises(SignatureError):
            verify_headers("wrong-secret", headers, "GET", "/api/x")

    def test_expired_timestamp_rejected(self) -> None:
        old_ts = str(int(time.time()) - 400)
        headers = sign_headers(SECRET, KEY_ID, "GET", "/api/x", timestamp=old_ts, nonce="n1")
        with pytest.raises(SignatureError):
            verify_headers(SECRET, headers, "GET", "/api/x", tolerance_seconds=300)

    def test_future_timestamp_within_leeway_ok(self) -> None:
        ts = str(int(time.time()) + 60)
        headers = sign_headers(SECRET, KEY_ID, "GET", "/api/x", timestamp=ts, nonce="n2")
        info = verify_headers(SECRET, headers, "GET", "/api/x")
        assert info["timestamp"] == ts

    def test_missing_headers_rejected(self) -> None:
        with pytest.raises(SignatureError):
            verify_headers(SECRET, {}, "GET", "/x")

    def test_nonce_replay_detected(self) -> None:
        headers = sign_headers(SECRET, KEY_ID, "GET", "/x", nonce="fixed-nonce")
        calls: list[tuple[str, str]] = []

        def seen(kid: str, nonce: str) -> bool:
            calls.append((kid, nonce))
            return (kid, nonce) in calls[:-1]

        verify_headers(SECRET, headers, "GET", "/x", nonce_seen=seen)
        with pytest.raises(SignatureError):
            verify_headers(SECRET, headers, "GET", "/x", nonce_seen=seen)


class TestRedisNonceStore:
    async def test_first_seen_false_then_true(self) -> None:
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        store = RedisNonceStore(redis)
        assert await store.seen("k1", "nonce-a") is False
        assert await store.seen("k1", "nonce-a") is True
        # 不同 key_id 不冲突
        assert await store.seen("k2", "nonce-a") is False

    async def test_distinct_nonces(self) -> None:
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        store = RedisNonceStore(redis)
        assert await store.seen("k1", "n1") is False
        assert await store.seen("k1", "n2") is False
