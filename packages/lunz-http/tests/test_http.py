"""lunz-http 单元测试。"""

from __future__ import annotations

import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import httpx
import pytest
import respx
from lunz.core.errors import DependencyUnavailable, UpstreamError, UpstreamTimeout
from lunz.http import (
    NetguardBlocked,
    create_client,
    parse_java_error_body,
    retryable_response,
    translate_httpx_error,
    validate_outbound_url,
    with_retry,
)

pytestmark = pytest.mark.asyncio


async def test_validate_outbound_blocks_private() -> None:
    with pytest.raises(NetguardBlocked):
        await validate_outbound_url("http://127.0.0.1/x")
    with pytest.raises(NetguardBlocked):
        await validate_outbound_url("http://192.168.1.1/x")
    with pytest.raises(NetguardBlocked):
        await validate_outbound_url("ftp://example.com/x")


async def test_validate_outbound_allows_private_when_configured() -> None:
    await validate_outbound_url("http://127.0.0.1/x", allow_private=True)
    await validate_outbound_url("http://internal.corp.local/x", allowed_suffixes=(".corp.local",))


async def test_validate_outbound_public_ip() -> None:
    await validate_outbound_url("http://8.8.8.8/x")


def test_translate_httpx_error() -> None:
    timeout_err = translate_httpx_error(httpx.ReadTimeout("t"), service="UCS")
    assert isinstance(timeout_err, UpstreamTimeout)
    assert timeout_err.code == "UPSTREAM_TIMEOUT"
    connect_err = translate_httpx_error(httpx.ConnectError("x"), service="UCS")
    assert isinstance(connect_err, DependencyUnavailable)


def test_parse_java_error_body_shapes() -> None:
    assert parse_java_error_body({"code": 40001, "message": "无效"}) == ("40001", "无效")
    assert parse_java_error_body({"errorCode": "UCS_X", "errorMessage": "m"}) == ("UCS_X", "m")
    assert parse_java_error_body({"error": {"code": "X", "message": "m"}}) == ("X", "m")
    assert parse_java_error_body({}) == ("", "")


@respx.mock
async def test_create_client_request() -> None:
    respx.get("https://api.example.com/ping").mock(return_value=httpx.Response(200, json={"ok": True}))
    client = create_client(base_url="https://api.example.com", timeout_read=5)
    try:
        response = await client.get("/ping")
        assert response.status_code == 200
        assert response.json()["ok"] is True
    finally:
        await client.aclose()


async def test_with_retry_recovers() -> None:
    attempts = 0

    async def flaky() -> str:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise httpx.ConnectError("boom")
        return "ok"

    result = await with_retry(flaky, attempts=3, min_wait=0.001, max_wait=0.01)
    assert result == "ok"
    assert attempts == 3


async def test_with_retry_gives_up() -> None:
    async def always_fail() -> str:
        raise httpx.ConnectError("boom")

    with pytest.raises(httpx.ConnectError):
        await with_retry(always_fail, attempts=2, min_wait=0.001, max_wait=0.01)


async def test_with_retry_on_result() -> None:
    calls = 0

    async def responder() -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503 if calls < 2 else 200)

    result = await with_retry(
        responder,
        attempts=3,
        min_wait=0.001,
        max_wait=0.01,
        retry_on_result=retryable_response,
    )
    assert result.status_code == 200


async def test_with_retry_returns_last_result() -> None:
    async def always_503() -> httpx.Response:
        return httpx.Response(503)

    result = await with_retry(
        always_503,
        attempts=2,
        min_wait=0.001,
        max_wait=0.01,
        retry_on_result=retryable_response,
    )
    assert result.status_code == 503


def test_translate_upstream_error_type() -> None:
    err = UpstreamError("x")
    assert err.status_code == 502
