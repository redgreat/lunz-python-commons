"""UCS 角色映射：token 里的角色码 → 本系统角色码。

配置形如 {"UCS_ADMIN": "admin", "UCS_USER": "user"}；
required_roles 中任一命中才允许登录本系统（对齐 CRM「没有瑞赢角色拒绝登录」）。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RoleMapping:
    mapping: dict[str, str] = field(default_factory=dict)
    required: tuple[str, ...] = ()

    def map_roles(self, ucs_roles: list[str]) -> list[str]:
        """把 UCS 角色码映射为本系统角色码；未配置的 UCS 角色丢弃。"""
        out: list[str] = []
        for role in ucs_roles:
            mapped = self.mapping.get(role)
            if mapped and mapped not in out:
                out.append(mapped)
        return out

    def has_required_role(self, ucs_roles: list[str]) -> bool:
        """required 为空表示不限制；否则 UCS 角色里至少一个能映射到 required 中的本系统角色。"""
        if not self.required:
            return True
        return any(role in self.required for role in self.map_roles(ucs_roles))
