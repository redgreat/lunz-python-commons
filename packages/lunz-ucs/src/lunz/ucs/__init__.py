"""用户中心（UCS）集成：登录转发、JWT 验签、菜单/widget、角色映射、FastAPI 依赖。"""

from __future__ import annotations

from lunz.ucs.client import UcsClient, UcsError
from lunz.ucs.fastapi import CurrentUser, UcsSecurity
from lunz.ucs.jwt import JwksCache, UcsIdentity, UcsTokenVerifier
from lunz.ucs.roles import RoleMapping
from lunz.ucs.widgets import allows, authorised_widget_ids

__all__ = [
    "CurrentUser",
    "JwksCache",
    "RoleMapping",
    "UcsClient",
    "UcsError",
    "UcsIdentity",
    "UcsSecurity",
    "UcsTokenVerifier",
    "allows",
    "authorised_widget_ids",
]
