"""FastAPI 集成：当前用户依赖、按钮权限校验。

服务侧用法：

    verifier = UcsTokenVerifier(jwks, ...)
    security = UcsSecurity(verifier)

    @router.get("/channels")
    async def list_channels(user=Depends(security.require_widget("channel:view"))): ...

staff_id 解析由服务注入：UCS 令牌只有登录名，本系统 staff.id 需查 identity_bindings。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import Request
from fastapi.security.utils import get_authorization_scheme_param
from lunz.core import context
from lunz.core.errors import Forbidden, Unauthenticated
from lunz.ucs.jwt import UcsIdentity, UcsTokenVerifier


@dataclass
class CurrentUser:
    identity: UcsIdentity
    staff_id: str = ""
    widgets: frozenset[str] = frozenset()
    system_roles: tuple[str, ...] = ()


StaffIdResolver = Callable[[UcsIdentity], Awaitable[str]]
WidgetsResolver = Callable[[UcsIdentity], Awaitable[frozenset[str]]]


class UcsSecurity:
    """认证 / 授权依赖工厂。"""

    def __init__(
        self,
        verifier: UcsTokenVerifier,
        *,
        staff_id_resolver: StaffIdResolver | None = None,
        widgets_resolver: WidgetsResolver | None = None,
    ) -> None:
        self.verifier = verifier
        self.staff_id_resolver = staff_id_resolver
        self.widgets_resolver = widgets_resolver

    async def _load_user(self, request: Request) -> CurrentUser:
        authorization = request.headers.get("Authorization", "")
        scheme, token = get_authorization_scheme_param(authorization)
        if scheme.lower() != "bearer" or not token:
            raise Unauthenticated("缺少 Bearer 令牌")
        identity = await self.verifier.verify(token)

        staff_id = ""
        if self.staff_id_resolver:
            staff_id = await self.staff_id_resolver(identity)
        widgets: frozenset[str] = frozenset()
        if self.widgets_resolver:
            widgets = await self.widgets_resolver(identity)

        context.set_staff_id(staff_id or None)
        context.set_operator(identity.username or None)
        request.state.ucs_identity = identity
        return CurrentUser(identity=identity, staff_id=staff_id, widgets=widgets)

    async def current_user(self, request: Request) -> CurrentUser:
        """FastAPI 依赖：任意已登录用户。"""
        return await self._load_user(request)

    def require_widget(self, *required: str) -> Callable[[Request], Awaitable[CurrentUser]]:
        """FastAPI 依赖工厂：要求持有任一 widget（widgets_resolver 未配置时只验证登录）。"""

        async def dependency(request: Request) -> CurrentUser:
            user = await self._load_user(request)
            if required and self.widgets_resolver is not None and not any(item in user.widgets for item in required):
                raise Forbidden("无此功能权限")
            return user

        return dependency
