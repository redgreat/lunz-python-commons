"""UCS 客户端：登录 / 刷新 / 菜单代拉，原样透传上游响应（对齐 CRM Java UcsTokenClient）。

原则：
- 4xx 原样带回，不重试、不包装；
- 网络异常转换为 DependencyUnavailable；
- 不在本层签发任何本地令牌。
"""

from __future__ import annotations

from typing import Any

import httpx
from lunz.core.errors import DependencyUnavailable


class UcsError(Exception):
    """UCS 返回非 2xx：携带状态码与原样响应体。"""

    def __init__(self, status_code: int, body: dict[str, Any]) -> None:
        self.status_code = status_code
        self.body = body
        super().__init__(f"UCS 返回 {status_code}")


class UcsClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        token_endpoint: str,
        menus_url: str,
        client_id: str,
        client_secret: str,
        scopes: str = "",
    ) -> None:
        self._client = client
        self.token_endpoint = token_endpoint
        self.menus_url = menus_url
        self.client_id = client_id
        self.client_secret = client_secret
        self.scopes = scopes

    def _base_form(self, grant_type: str | None = None) -> dict[str, str]:
        form = {"client_id": self.client_id, "client_secret": self.client_secret}
        if self.scopes:
            form["scope"] = self.scopes
        if grant_type:
            form["grant_type"] = grant_type
        return form

    async def _post_token(self, form: dict[str, str]) -> dict[str, Any]:
        try:
            response = await self._client.post(
                self.token_endpoint,
                data=form,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        except httpx.HTTPError as exc:
            raise DependencyUnavailable("登录服务暂不可用") from exc
        body: dict[str, Any]
        try:
            body = response.json()
        except ValueError:
            body = {}
        if "errorMessage" not in body and body.get("error_description"):
            body["errorMessage"] = body["error_description"]
        if response.status_code >= 400:
            raise UcsError(response.status_code, body)
        return body

    async def password_login(self, username: str, password: str) -> dict[str, Any]:
        form = self._base_form("password")
        form.update({"username": username, "password": password})
        return await self._post_token(form)

    async def refresh_token(self, refresh_token: str) -> dict[str, Any]:
        form = self._base_form("refresh_token")
        form["refresh_token"] = refresh_token
        return await self._post_token(form)

    async def client_credentials(self) -> dict[str, Any]:
        return await self._post_token(self._base_form("client_credentials"))

    async def fetch_menus(self, authorization: str) -> tuple[int, Any]:
        """代拉菜单，返回 (状态码, 解析后的 JSON)。原样透传上游结果。"""
        try:
            response = await self._client.get(
                self.menus_url,
                headers={"Authorization": authorization},
            )
        except httpx.HTTPError as exc:
            raise DependencyUnavailable("菜单服务暂不可用") from exc
        try:
            body = response.json()
        except ValueError:
            body = None
        return response.status_code, body
