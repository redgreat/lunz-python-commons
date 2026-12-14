"""出站 SSRF 防护：解析目标主机，拒绝回环 / 私网 / 链路本地地址（对齐 CRM AI net_guard 思路）。

规则：
- 默认仅允许公网地址；内网依赖（UCS、OSS 内网端点）显式加白名单后缀。
- 校验发生在请求前；重定向目标经响应钩子再校验。
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx
from lunz.core.errors import ApiError


class NetguardBlocked(ApiError):
    status_code = 400
    code = "OUTBOUND_HOST_BLOCKED"
    default_message = "目标地址不在允许的出站范围内"


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified
    )


async def resolve_host_ips(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        ip = ipaddress.ip_address(host)
        return [ip]
    except ValueError:
        pass
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return []
    out: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        try:
            out.append(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    return out


async def validate_outbound_url(
    url: str,
    *,
    allowed_suffixes: tuple[str, ...] = (),
    allow_private: bool = False,
) -> None:
    """校验出站 URL；不合规抛 NetguardBlocked。

    - scheme 只允许 http/https；
    - 主机名以 allowed_suffixes 之一结尾（公司内部域名）时跳过 IP 检查；
    - allow_private=True 用于测试与内网部署。
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise NetguardBlocked(f"出站协议 {parts.scheme!r} 不允许")
    host = parts.hostname
    if not host:
        raise NetguardBlocked("出站地址缺少主机名")
    host = host.lower()
    if allow_private or any(host.endswith(suffix.lower()) for suffix in allowed_suffixes):
        return
    ips = await resolve_host_ips(host)
    if not ips:
        raise NetguardBlocked(f"主机 {host} 无法解析")
    if any(not _is_public_ip(ip) for ip in ips):
        raise NetguardBlocked(f"主机 {host} 解析到非公网地址")


class NetguardRedirectHook:
    """httpx 响应事件钩子：校验重定向链最终目标（httpx 自动跟随重定向后触发）。"""

    def __init__(self, *, allowed_suffixes: tuple[str, ...] = (), allow_private: bool = False) -> None:
        self.allowed_suffixes = allowed_suffixes
        self.allow_private = allow_private

    async def __call__(self, response: httpx.Response) -> None:
        for item in (*response.history, response):
            await validate_outbound_url(
                str(item.url),
                allowed_suffixes=self.allowed_suffixes,
                allow_private=self.allow_private,
            )
