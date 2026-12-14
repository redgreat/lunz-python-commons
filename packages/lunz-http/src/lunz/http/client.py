"""httpx 异步客户端工厂：统一超时 / 连接池 / 出站防护 / 日志钩子。"""

from __future__ import annotations

from typing import Any

import httpx
from lunz.http.netguard import NetguardRedirectHook, validate_outbound_url


def create_client(
    *,
    base_url: str = "",
    timeout_connect: float = 3.0,
    timeout_read: float = 30.0,
    timeout_write: float = 10.0,
    max_connections: int = 100,
    max_keepalive: int = 20,
    headers: dict[str, str] | None = None,
    netguard: bool = False,
    netguard_allowed_suffixes: tuple[str, ...] = (),
    netguard_allow_private: bool = False,
    event_hooks: dict[str, list[Any]] | None = None,
    http2: bool = False,
) -> httpx.AsyncClient:
    """创建长生命周期 AsyncClient（在 lifespan 创建与关闭，禁止每请求新建）。

    netguard=True 时对重定向目标做 SSRF 校验；请求前的首次校验由调用方
    `validate_outbound_url` 完成（因为 base_url 可能运维配置为内网域名）。
    """
    timeout = httpx.Timeout(timeout_read, connect=timeout_connect, write=timeout_write)
    limits = httpx.Limits(max_connections=max_connections, max_keepalive_connections=max_keepalive)
    hooks: dict[str, list[Any]] = {"request": [], "response": []}
    if event_hooks:
        for key, value in event_hooks.items():
            hooks.setdefault(key, []).extend(value)
    if netguard:
        hooks.setdefault("response", []).append(
            NetguardRedirectHook(allowed_suffixes=netguard_allowed_suffixes, allow_private=netguard_allow_private)
        )
    client = httpx.AsyncClient(
        base_url=base_url,
        timeout=timeout,
        limits=limits,
        headers=headers,
        event_hooks={key: value for key, value in hooks.items() if value},
        http2=http2,
    )
    return client


__all__ = ["create_client", "validate_outbound_url"]
