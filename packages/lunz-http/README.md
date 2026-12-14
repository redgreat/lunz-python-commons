# lunz-http

出站 HTTP：httpx 客户端工厂、默认超时、SSRF 守卫、重试策略、错误脱敏

导入名：`lunz.http`。设计见网关仓 `ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 计划模块

- `client.py`：`AsyncClient` 工厂
- `netguard.py`：出站地址校验（禁内网 / 元数据、白名单、强制 https）
- `retry.py`：幂等请求重试策略
- `errors.py`：外部错误响应转换为 `ApiError`（含 Java `lunz-kernel` 适配器）
