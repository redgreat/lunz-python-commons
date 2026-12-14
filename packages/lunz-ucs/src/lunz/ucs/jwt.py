"""UCS JWT 验签：httpx 异步 JWKS 拉取缓存 + RS256 校验 + 标准声明提取。

不用 PyJWKClient：它走 urllib 同步请求，既阻塞事件循环，也无法统一出站管控。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt as pyjwt
from jwt import PyJWK
from lunz.core.errors import DependencyUnavailable, Unauthenticated


@dataclass
class UcsIdentity:
    """验签后的用户身份。"""

    username: str
    subject: str
    staff_no: str = ""
    display_name: str = ""
    roles: list[str] = field(default_factory=list)
    claims: dict[str, Any] = field(default_factory=dict)
    token_type: str = ""
    expires_at: float = 0.0


class JwksCache:
    """JWKS 缓存：按 kid 索引；未命中或过期时刷新（并发合并、限频）。"""

    def __init__(
        self,
        client: httpx.AsyncClient,
        jwks_url: str,
        *,
        cache_ttl: float = 300.0,
        min_refresh_interval: float = 10.0,
    ) -> None:
        self._client = client
        self.jwks_url = jwks_url
        self.cache_ttl = cache_ttl
        self.min_refresh_interval = min_refresh_interval
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = 0.0
        self._last_refresh_attempt = 0.0
        self._lock = asyncio.Lock()

    async def _fetch(self) -> None:
        try:
            response = await self._client.get(self.jwks_url)
        except httpx.HTTPError as exc:
            raise DependencyUnavailable("身份服务暂不可用") from exc
        if response.status_code != 200:
            raise DependencyUnavailable(f"身份服务返回 {response.status_code}")
        data = response.json()
        keys: dict[str, PyJWK] = {}
        for item in data.get("keys", []):
            kid = item.get("kid")
            if kid:
                keys[kid] = PyJWK.from_dict(item)
        if not keys:
            raise DependencyUnavailable("身份服务密钥集为空")
        self._keys = keys
        self._fetched_at = time.monotonic()

    async def _ensure_fresh(self) -> None:
        if self._keys and time.monotonic() - self._fetched_at < self.cache_ttl:
            return
        async with self._lock:
            if self._keys and time.monotonic() - self._fetched_at < self.cache_ttl:
                return
            if time.monotonic() - self._last_refresh_attempt < self.min_refresh_interval and self._keys:
                return
            self._last_refresh_attempt = time.monotonic()
            await self._fetch()

    async def get_signing_key(self, token: str) -> PyJWK:
        try:
            header = pyjwt.get_unverified_header(token)
        except pyjwt.exceptions.PyJWTError as exc:
            raise Unauthenticated("令牌格式无效") from exc
        kid = header.get("kid")
        if not kid:
            raise Unauthenticated("令牌缺少 kid")

        await self._ensure_fresh()
        key = self._keys.get(kid)
        if key is not None:
            return key

        # 未知 kid：强制刷新一次再查（密钥轮换场景）
        async with self._lock:
            if time.monotonic() - self._last_refresh_attempt >= self.min_refresh_interval:
                self._last_refresh_attempt = time.monotonic()
                await self._fetch()
        key = self._keys.get(kid)
        if key is None:
            raise Unauthenticated("令牌签名密钥未知")
        return key


def extract_roles(claims: dict[str, Any]) -> list[str]:
    """角色声明兼容多种形态：roles / authorities / role，字符串或数组。"""
    for key in ("roles", "authorities", "role", "authoritiesStr"):
        value = claims.get(key)
        if isinstance(value, list):
            return [str(item) for item in value]
        if isinstance(value, str) and value.strip():
            return [part.strip() for part in value.split(",") if part.strip()]
    return []


class UcsTokenVerifier:
    """UCS 令牌验签器。issuer 为空则不校验 iss。"""

    def __init__(
        self,
        jwks: JwksCache,
        *,
        issuer: str = "",
        audience: str = "",
        leeway: float = 30.0,
    ) -> None:
        self.jwks = jwks
        self.issuer = issuer
        self.audience = audience
        self.leeway = leeway

    async def verify(self, token: str) -> UcsIdentity:
        if not token:
            raise Unauthenticated("缺少访问令牌")
        signing_key = await self.jwks.get_signing_key(token)

        options: dict[str, Any] = {"require": ["exp"]}
        kwargs: dict[str, Any] = {
            "algorithms": ["RS256", "RS384", "RS512"],
            "leeway": self.leeway,
            "options": options,
        }
        if self.issuer:
            kwargs["issuer"] = self.issuer
        if self.audience:
            kwargs["audience"] = self.audience
        else:
            options["verify_aud"] = False
        try:
            claims = pyjwt.decode(token, signing_key.key, **kwargs)
        except pyjwt.exceptions.ExpiredSignatureError as exc:
            raise Unauthenticated("令牌已过期") from exc
        except pyjwt.exceptions.PyJWTError as exc:
            raise Unauthenticated("令牌无效") from exc

        return UcsIdentity(
            username=str(claims.get("user_name") or claims.get("username") or claims.get("sub") or ""),
            subject=str(claims.get("sub") or ""),
            staff_no=str(claims.get("staff_no") or claims.get("staffNo") or ""),
            display_name=str(claims.get("name") or claims.get("display_name") or ""),
            roles=extract_roles(claims),
            claims=claims,
            token_type=str(claims.get("tokenType") or ""),
            expires_at=float(claims.get("exp") or 0),
        )
