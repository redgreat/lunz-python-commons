"""Nacos 配置中心客户端：OpenAPI HTTP 实现。

实现依据 Nacos 官方 OpenAPI 文档：
- 拉取：`GET /nacos/v2/cs/config?dataId=&group=&namespaceId=`
  —— v2 返回统一封套 {"code": 0, "data": "<配置原文>"}；v2 接口自 Nacos 2.2 起；
  对更老服务端自动回退 v1 `GET /nacos/v1/cs/configs`（返回纯文本原文）；
- 认证：开启鉴权时先登录换 accessToken——优先 `POST /nacos/v3/auth/user/login`
  （Nacos 3.x），404 时回退 `/nacos/v1/auth/login`（2.x）；请求携带
  `Authorization: Bearer <token>`（亦兼容 accessToken query 参数）；
- 变更监听：v2+ 的 HTTP OpenAPI **不提供**监听接口（官方客户端走 gRPC）。
  本实现的热监听用定时轮询（`watch` 参数 poll_interval，默认 30s）——
  对公司内部网络这个量级完全够用；有更高实时性要求再引入官方 gRPC SDK。

token 有效期（tokenTtl，默认 18000s）内复用，401 时自动重新登录一次。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from lunz.config.remote import RemoteConfigError, merge_namespace_overlay

if TYPE_CHECKING:
    import httpx

logger = logging.getLogger("lunz.config.nacos")


def data_id_format_hint(data_id: str) -> str:
    """dataId 后缀即格式：app.yaml → yaml；app.properties → properties；无后缀按 properties。"""
    lowered = data_id.lower()
    for suffix in (".yaml", ".yml", ".json", ".properties"):
        if lowered.endswith(suffix):
            return suffix.lstrip(".")
    return "properties"


class NacosConfigClient:
    """Nacos 配置客户端（异步）。

    参数：
      server_url：如 http://nacos.internal:8848（不含路径）；
      username/password：开启鉴权时必填（未开启则不需要）；
      namespace_id：命名空间 ID（注意是 ID 不是名称），默认 public（空串）；
      group：默认 DEFAULT_GROUP；
      timeout：请求超时秒数。
    """

    def __init__(
        self,
        server_url: str,
        *,
        username: str | None = None,
        password: str | None = None,
        namespace_id: str = "",
        group: str = "DEFAULT_GROUP",
        timeout: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        try:
            import httpx  # noqa: F401
        except ImportError as exc:
            raise RemoteConfigError("缺少 httpx：请安装 lunz-config[remote]") from exc
        self._server = server_url.rstrip("/")
        self._username = username
        self._password = password
        self._namespace_id = namespace_id
        self._group = group
        self._timeout = timeout
        self._client = client
        self._owns_client = client is None
        self._token: str | None = None

    async def __aenter__(self) -> NacosConfigClient:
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

    async def _login(self) -> None:
        """用户名密码换 accessToken：v3 路径优先，404 回退 v1。"""
        if not self._username:
            return
        client = self._ensure_client()
        last_error = ""
        for path in ("/nacos/v3/auth/user/login", "/nacos/v1/auth/login"):
            try:
                response = await client.post(
                    f"{self._server}{path}",
                    data={"username": self._username, "password": self._password or ""},
                )
            except Exception as exc:  # noqa: BLE001 - 网络错误统一包装
                raise RemoteConfigError(f"Nacos 登录请求失败：{type(exc).__name__}") from exc
            if response.status_code == 404:
                continue
            if response.status_code != 200:
                last_error = f"HTTP {response.status_code} {response.text[:150]}"
                continue
            try:
                data = response.json()
            except ValueError:
                last_error = "登录响应不是 JSON"
                continue
            token = data.get("accessToken") or (data.get("data") or {}).get("accessToken")
            if token:
                self._token = str(token)
                return
            last_error = f"登录响应缺少 accessToken：{str(data)[:150]}"
        raise RemoteConfigError(f"Nacos 登录失败：{last_error or '认证端点不存在（v3/v1 均 404）'}")

    async def _request_get(self, path: str, params: dict[str, str]) -> httpx.Response:
        client = self._ensure_client()
        headers: dict[str, str] = {}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            return await client.get(f"{self._server}{path}", params=params, headers=headers)
        except Exception as exc:  # noqa: BLE001
            raise RemoteConfigError(f"Nacos 请求失败：{type(exc).__name__}") from exc

    async def get_config(self, data_id: str, *, group: str | None = None) -> str:
        """拉取配置原文。v2 优先，404 回退 v1；401 时重新登录重试一次。"""
        params = {
            "dataId": data_id,
            "group": group or self._group,
            "namespaceId": self._namespace_id,
            "tenant": self._namespace_id,  # v1 用 tenant，v2 用 namespaceId，同传无害
        }
        for attempt in range(2):
            response = await self._request_get("/nacos/v2/cs/config", params)
            if response.status_code == 401 and attempt == 0 and self._username:
                await self._login()
                continue
            if response.status_code == 404:
                return await self._get_config_v1(data_id, group=group)
            if response.status_code == 200:
                return self._parse_v2_envelope(response, data_id)
            raise RemoteConfigError(f"Nacos 拉取失败：HTTP {response.status_code} {response.text[:150]}")
        raise RemoteConfigError("Nacos 拉取失败：重登后仍 401，检查账号权限")

    def _parse_v2_envelope(self, response: httpx.Response, data_id: str) -> str:
        try:
            envelope = response.json()
        except ValueError:
            # 部分 2.x 版本的 v2 端点直接返回纯文本（非封套）——按原文处理
            return response.text
        data = envelope.get("data")
        if data is None and envelope.get("code") not in (0, "0", None):
            raise RemoteConfigError(f"Nacos 返回错误：{envelope.get('message')}（dataId={data_id}）")
        return "" if data is None else str(data)

    async def _get_config_v1(self, data_id: str, *, group: str | None = None) -> str:
        params = {
            "dataId": data_id,
            "group": group or self._group,
            "tenant": self._namespace_id,
        }
        if self._token:
            params["accessToken"] = self._token
        response = await self._request_get("/nacos/v1/cs/configs", params)
        if response.status_code == 404:
            raise RemoteConfigError(f"Nacos 配置不存在：{data_id}（group={group or self._group}）")
        if response.status_code in (401, 403):
            raise RemoteConfigError("Nacos 访问未授权：检查账号与命名空间权限")
        if response.status_code != 200:
            raise RemoteConfigError(f"Nacos 拉取失败：HTTP {response.status_code}")
        return response.text

    async def watch(
        self,
        data_ids: list[str],
        on_change: Callable[[str, str], Awaitable[None]],
        *,
        group: str | None = None,
        poll_interval: float = 30.0,
        stop: asyncio.Event | None = None,
    ) -> None:
        """轮询监听配置变更：内容 MD5 变化时回调 on_change(data_id, content)。

        v2+ HTTP API 无监听端点（官方走 gRPC），轮询是公司内网场景下
        最简单可靠的形式。后台任务用法：asyncio.create_task(...)；stop.set() 退出。
        """
        digests: dict[str, str] = {}
        first_round = True
        while stop is None or not stop.is_set():
            for data_id in data_ids:
                try:
                    content = await self.get_config(data_id, group=group)
                except RemoteConfigError:
                    logger.warning("Nacos 轮询拉取失败：%s", data_id, exc_info=True)
                    continue
                digest = hashlib.md5(content.encode("utf-8"), usedforsecurity=False).hexdigest()
                if first_round:
                    digests[data_id] = digest
                    continue
                if digests.get(data_id) != digest:
                    digests[data_id] = digest
                    try:
                        await on_change(data_id, content)
                    except Exception:  # noqa: BLE001 - 回调异常不中断监听
                        logger.exception("Nacos 变更回调失败：%s", data_id)
            first_round = False
            await asyncio.sleep(poll_interval)


async def fetch_nacos_overlay(config: Any) -> dict[str, Any]:
    """按 bootstrap 配置从 Nacos 拉取并合并 overlay。

    config 属性：server_url, username/password（可选）, namespace_id, group,
    data_ids（格式由后缀决定：app.yaml/app.properties/...）。
    """
    if config is None:
        raise RemoteConfigError("provider=nacos 但缺少 nacos 配置块")
    server_url = getattr(config, "server_url", "") or ""
    if not server_url:
        raise RemoteConfigError("nacos 配置缺少 server_url")
    data_ids = list(getattr(config, "data_ids", None) or [])
    if not data_ids:
        raise RemoteConfigError("nacos 配置缺少 data_ids")

    overlay: dict[str, Any] = {}
    async with NacosConfigClient(
        server_url,
        username=getattr(config, "username", "") or None,
        password=getattr(config, "password", "") or None,
        namespace_id=getattr(config, "namespace_id", "") or "",
        group=getattr(config, "group", "") or "DEFAULT_GROUP",
    ) as client:
        if client._username:  # noqa: SLF001 - 同模块内部用法
            await client._login()  # noqa: SLF001
        for data_id in data_ids:
            content = await client.get_config(data_id)
            overlay = merge_namespace_overlay(overlay, content, data_id_format_hint(data_id))
    return overlay


__all__ = [
    "NacosConfigClient",
    "data_id_format_hint",
    "fetch_nacos_overlay",
]
