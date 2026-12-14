# 变更记录

## 0.1.0（未发布）

- 实现服务间 HMAC-SHA256 签名 / 验签，与 Java `AiHmacSigner` 字节级兼容（签名串、空体 sha256、user_name 百分号编码）
- `sign_headers` 出站签名、`verify_headers` 验签（时间窗防重放、nonce 回调）
- nonce 防重放存储：`RedisNonceStore`、`PgNonceStore`
- FastAPI 集成：`require_signature` 依赖（`lunz.signing.fastapi`，extra `fastapi`）
