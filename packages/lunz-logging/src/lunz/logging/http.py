"""httpx 出站请求日志钩子：记录目标与耗时，不记 body，URL 中的敏感参数打码。"""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

logger = logging.getLogger("lunz.http")

SENSITIVE_QUERY_KEYS = {"key", "token", "secret", "api_key", "apikey", "access_token", "password"}


def sanitize_url(url: str) -> str:
    """query 中敏感参数值替换为 ***。"""
    parts = urlsplit(url)
    if not parts.query:
        return url
    pairs = [
        (key, "REDACTED" if key.lower() in SENSITIVE_QUERY_KEYS else value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), parts.fragment))


async def log_request(request: httpx.Request) -> None:
    request.extensions["lunz_log_start"] = time.perf_counter()


async def log_response(response: httpx.Response) -> None:
    start = response.request.extensions.get("lunz_log_start")
    elapsed_ms = round((time.perf_counter() - start) * 1000, 1) if start else None
    logger.info(
        "http.outbound %s %s -> %s",
        response.request.method,
        sanitize_url(str(response.request.url)),
        response.status_code,
        extra={"extra_fields": {"elapsed_ms": elapsed_ms, "status": response.status_code}},
    )


def outbound_event_hooks() -> dict[str, list[Any]]:
    """挂到 httpx.AsyncClient(event_hooks=...)。"""
    return {"request": [log_request], "response": [log_response]}
