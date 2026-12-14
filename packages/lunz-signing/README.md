# lunz-signing

服务间 HMAC 签名：与 Java AiHmacSigner 兼容的签名验签、nonce 防重放

导入名：`lunz.signing`。设计见网关仓 `ai-gateway-api/docs/Python公共包与SDK规划.md`。

## 计划模块

- `hmac_auth.py`：签名串、签名、验签（时间窗）
- `nonce.py`：nonce 存储接口；`[redis]` / `[postgres]` 实现
- `httpx_auth.py`（`[httpx]`）：出站自动签名
- `fastapi.py`（`[fastapi]`）：验签依赖
