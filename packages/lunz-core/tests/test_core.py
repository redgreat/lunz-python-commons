"""lunz-core 单元测试。"""

from __future__ import annotations

import uuid

import pytest
from lunz.core import (
    ApiError,
    RateLimited,
    ValidationFailed,
    assert_code_registry,
    context,
    is_valid_code,
    masking,
    new_uuid7,
    timeutil,
    validate_payload,
)
from lunz.core.errors import PayloadTooLarge
from lunz.core.ids import is_uuid7


def test_api_error_body() -> None:
    err = ValidationFailed(fields={"name": "必填"})
    body = err.to_body(request_id="r1")
    assert body["error"]["code"] == "VALIDATION_FAILED"
    assert body["error"]["details"]["fields"] == {"name": "必填"}
    assert body["error"]["request_id"] == "r1"
    assert err.status_code == 422


def test_rate_limited_retry_after() -> None:
    err = RateLimited(retry_after=3.5)
    assert err.details["retry_after"] == 3.5
    assert err.status_code == 429


def test_error_inheritance() -> None:
    assert isinstance(ValidationFailed(), ApiError)


def test_is_valid_code() -> None:
    assert is_valid_code("NOT_FOUND")
    assert is_valid_code("CHANNEL_NOT_VERIFIED")
    assert not is_valid_code("not_found")
    assert not is_valid_code("A")
    assert not is_valid_code("A-B")


def test_assert_code_registry_ok() -> None:
    ns = {"CHANNEL_NOT_VERIFIED": ("CHANNEL_NOT_VERIFIED", 409, "渠道未通过测连"), "_x": 1}
    assert_code_registry(ns)


def test_assert_code_registry_rejects_duplicates() -> None:
    ns = {
        "A": ("SAME_CODE", 409, "含义"),
        "B": ("SAME_CODE", 400, "含义"),
    }
    with pytest.raises(AssertionError):
        assert_code_registry(ns)


def test_assert_code_registry_rejects_lowercase() -> None:
    with pytest.raises(AssertionError):
        assert_code_registry({"X": ("lower_case", 400, "含义")})


def test_context_snapshot_roundtrip() -> None:
    context.set_request_id("r-1")
    context.set_staff_id("ST0000000001")
    snap = context.snapshot()
    assert snap == {"request_id": "r-1", "staff_id": "ST0000000001"}
    context.set_request_id(None)
    context.set_staff_id(None)
    assert context.snapshot() == {}


def test_timeutil_shanghai_day() -> None:
    start = timeutil.shanghai_day_start()
    assert start.hour == 0 and start.tzinfo is not None
    assert start.utcoffset().total_seconds() == 8 * 3600
    month = timeutil.shanghai_month_start()
    assert month.day == 1


def test_masking_mobile() -> None:
    assert masking.mask_mobile("13812345678") == "138****5678"
    assert masking.mask_mobile("12345") == "****"
    assert masking.mask_mobile(None) is None


def test_masking_secret() -> None:
    assert masking.mask_secret("sk-abcdef123456") == "****3456"


def test_redact_removes_keys_and_jwt() -> None:
    text = "failed: key sk-abcdefghijklmnop token eyJhbGciOiJ9.abcdefgh12.12345678 Bearer abcdefghijk"
    out = masking.redact(text)
    assert "sk-abcdefghijklmnop" not in out
    assert "eyJhbGciOiJ9" not in out
    assert "abcdefghijk" not in out


def test_redact_truncates() -> None:
    out = masking.redact("x" * 3000, limit=100)
    assert len(out) < 200
    assert "truncated" in out


def test_validate_payload_ok() -> None:
    validate_payload({"a": [1, 2, {"b": "x"}]})


def test_validate_payload_rejects_depth() -> None:
    node: dict[str, object] = {}
    cur = node
    for _ in range(20):
        cur["n"] = {}
        cur = cur["n"]  # type: ignore[assignment]
    with pytest.raises(PayloadTooLarge):
        validate_payload(node, max_depth=5)


def test_validate_payload_rejects_size() -> None:
    with pytest.raises(PayloadTooLarge):
        validate_payload({"x": "y" * 100}, max_bytes=50)


def test_uuid7() -> None:
    value = new_uuid7()
    assert is_uuid7(value)
    parsed = uuid.UUID(value)
    assert parsed.version == 7
    assert new_uuid7() != value
