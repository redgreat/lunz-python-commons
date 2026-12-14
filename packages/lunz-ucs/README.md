# lunz-ucs

用户中心 / 认证中心客户端：登录刷新、JWT 验签、菜单与按钮权限、角色映射

导入名：`lunz.ucs`。设计见网关仓 `ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 计划模块

- `client.py`：密码换票、刷新、用户信息、应用菜单
- `jwt.py`：JWKS 缓存验签（iss / aud / exp）
- `widgets.py`：从菜单树提取按钮码、权限判定
- `roles.py`：UCS 角色 → 本系统角色码映射
- `cache.py`（`[redis]`）：权限快照缓存
- `fastapi.py`（`[fastapi]`）：`current_user`、`require_widget`、登录 / 刷新 / 菜单路由工厂
