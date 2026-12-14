"""Apollo 配置中心客户端：官方多语言 HTTP 协议的原生实现。

实现依据 Apollo 官方文档《其它语言客户端接入指南》：
- 拉取（带缓存）：`GET {server}/configfiles/json/{appId}/{cluster}/{namespace}`
  —— properties 命名空间返回扁平键值 JSON；非 properties 返回 {"content": "..."}；
- 签名（应用开启访问密钥时）：
  `Authorization: Apollo {appId}:{base64(hmac-sha1(secret, timestamp + "\\n" + pathWithQuery))}`
  `Timestamp: {毫秒}`；
- 变更通知（长轮询）：`GET {server}/notifications/v2?appId=&cluster=&notifications=`
  —— 服务端 hold 60 秒，无变化 304、有变化返回最新 notificationId。

为什么自己实现：Apollo 官方只发 Java/.NET 客户端，社区 Python 客户端
（filamoon/pyapollo 等）年久失修；HTTP 协议本身小而稳定，原生实现零三方依赖。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from lunz.config.remote import RemoteConfigError, merge_namespace_overlay

if TYPE_CHECKING:
    import httpx

logger = logging.getLogger("lunz.config.apollo")


def sign_apollo(secret: str, timestamp_ms: int, path_with_query: str) -> str:
    """Apollo 签名：base64(hmac-sha1(secret, f"{timestamp}\\n{pathWithQuery}"))。"""
    string_to_sign = f"{timestamp_ms}\n{path_with_query}"
    digest = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def namespace_format_hint(namespace: str) -> str:
    """命名空间后缀即格式：application → properties；datasources.json → json。"""
    if "." in namespace:
        return namespace.rsplit(".", 1)[1]
    return "properties"


class ApolloClient:
    """Apollo 客户端（异步）。server_url 是 config service 或 meta server 地址。

    参数：
      server_url：如 http://apollo-config.internal:8080（不含路径）；
      app_id：应用在 Apollo 的 appId；
      cluster：默认 default；
      secret：应用访问密钥（可选；公司在 Portal 开启密钥时必填）；
      timeout：普通请求超时（秒）；长轮询请求自动放宽到 75 秒。
    """

    def __init__(
        self,
        server_url: str,
        app_id: str,
        *,
        cluster: str = "default",
        secret: str | None = None,
        timeout: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        try:
            import httpx  # noqa: F401
        except ImportError as exc:
            raise RemoteConfigError("缺少 httpx：请安装 lunz-config[remote]") from exc
        self._server = server_url.rstrip("/")
        self._app_id = app_id
        self._cluster = cluster
        self._secret = secret
        self._timeout = timeout
        self._client = client
        self._owns_client = client is None

    async def __aenter__(self) -> ApolloClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            import httpx

            self._client = httpx.AsyncClient(timeout=self._timeout)
            self._owns_client = True
        return self._client

    def _auth_headers(self, path_with_query: str) -> dict[str, str]:
        if not self._secret:
            return {}
        timestamp_ms = int(time.time() * 1000)
        signature = sign_apollo(self._secret, timestamp_ms, path_with_query)
        return {
            "Authorization": f"Apollo {self._app_id}:{signature}",
            "Timestamp": str(timestamp_ms),
        }

    async def _get(self, path: str, *, timeout: float | None = None) -> httpx.Response:  # noqa: ASYNC109 - 传 httpx 用，非 wait_for
        client = self._ensure_client()
        url = f"{self._server}{path}"
        headers = self._auth_headers(path)
        try:
            if timeout is not None:
                response = await client.get(url, headers=headers, timeout=timeout)
            else:
                response = await client.get(url, headers=headers)
        except Exception as exc:  # noqa: BLE001 - 网络错误统一包装
            raise RemoteConfigError(f"Apollo 请求失败：{type(exc).__name__} {exc}") from exc
        return response

    async def fetch_namespace(self, namespace: str, *, raw: bool = False) -> dict[str, Any]:
        """拉取一个命名空间的键值（带缓存接口）。

        properties 命名空间返回扁平键值；其他类型返回 {"content": "<原文>"}，
        由调用方按格式解析（fetch_apollo_overlay 已处理）。
        """
        ns = quote(namespace, safe="")
        path = f"/configfiles/json/{quote(self._app_id, safe='')}/{quote(self._cluster, safe='')}/{ns}"
        response = await self._get(path)
        if response.status_code == 404:
            raise RemoteConfigError(f"Apollo 命名空间不存在或未发布：{namespace}")
        if response.status_code in (401, 403):
            raise RemoteConfigError("Apollo 访问未授权：检查应用密钥（secret）配置")
        if response.status_code != 200:
            raise RemoteConfigError(f"Apollo 拉取失败：HTTP {response.status_code} {response.text[:200]}")
        data: dict[str, Any] = response.json()
        if raw:
            return data
        return data

    async def watch(
        self,
        namespaces: list[str],
        on_change: Callable[[str], Awaitable[None]],
        *,
        stop: asyncio.Event | None = None,
        retry_interval: float = 5.0,
    ) -> None:
        """长轮询监听命名空间变更：变化时对每个变更命名空间回调 on_change(namespace)。

        这是后台任务——用 asyncio.create_task 跑；stop.set() 后退出。
        本方法只做「通知」，热加载由调用方决定（重新拉取并应用）。
        """
        notifications: dict[str, int] = dict.fromkeys(namespaces, -1)
        while stop is None or not stop.is_set():
            payload = json.dumps(
                [{"namespaceName": ns, "notificationId": nid} for ns, nid in notifications.items()],
                separators=(",", ":"),
            )
            path = (
                f"/notifications/v2?appId={quote(self._app_id, safe='')}"
                f"&cluster={quote(self._cluster, safe='')}&notifications={quote(payload, safe='')}"
            )
            try:
                response = await self._get(path, timeout=75.0)
            except RemoteConfigError:
                logger.warning("Apollo 长轮询请求失败，%.0f 秒后重试", retry_interval, exc_info=True)
                await asyncio.sleep(retry_interval)
                continue
            if response.status_code == 304:
                continue
            if response.status_code != 200:
                logger.warning("Apollo 长轮询异常：HTTP %s，%.0f 秒后重试", response.status_code, retry_interval)
                await asyncio.sleep(retry_interval)
                continue
            changes: list[dict[str, Any]] = response.json()
            for change in changes:
                ns = change.get("namespaceName", "")
                nid = change.get("notificationId")
                if ns and isinstance(nid, int):
                    notifications[ns] = nid
                    try:
                        await on_change(ns)
                    except Exception:  # noqa: BLE001 - 回调异常不中断监听循环
                        logger.exception("Apollo 变更回调失败：%s", ns)


async def fetch_apollo_overlay(config: Any) -> dict[str, Any]:
    """按 bootstrap 配置从 Apollo 拉取并合并 overlay。

    config 属性：server_url, app_id, cluster（默认 default）, secret（可选）,
    namespaces（默认 ["application"]）。
    """
    if config is None:
        raise RemoteConfigError("provider=apollo 但缺少 apollo 配置块")
    server_url = getattr(config, "server_url", "") or ""
    app_id = getattr(config, "app_id", "") or ""
    if not server_url or not app_id:
        raise RemoteConfigError("apollo 配置缺少 server_url 或 app_id")
    cluster = getattr(config, "cluster", "") or "default"
    secret = getattr(config, "secret", "") or None
    namespaces = list(getattr(config, "namespaces", None) or ["application"])

    overlay: dict[str, Any] = {}
    async with ApolloClient(server_url, app_id, cluster=cluster, secret=secret) as client:
        for namespace in namespaces:
            data = await client.fetch_namespace(namespace)
            hint = namespace_format_hint(namespace)
            if "content" in data and len(data) == 1:
                # 非 properties 命名空间：content 是原文
                overlay = merge_namespace_overlay(overlay, str(data["content"]), hint)
            elif hint == "properties":
                # properties 命名空间：data 本身就是扁平键值
                lines = "\n".join(f"{k}={v}" for k, v in data.items())
                overlay = merge_namespace_overlay(overlay, lines, "properties")
            else:
                overlay = merge_namespace_overlay(overlay, str(data.get("content", "")), hint)
    return overlay


__all__ = [
    "ApolloClient",
    "fetch_apollo_overlay",
    "namespace_format_hint",
    "sign_apollo",
]
