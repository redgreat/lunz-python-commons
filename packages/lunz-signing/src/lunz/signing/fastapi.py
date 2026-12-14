"""FastAPI 集成：验签依赖工厂。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import Request
from lunz.core.errors import Unauthenticated
from lunz.signing.core import SignatureError, verify_headers
from lunz.signing.nonce import NonceStore

SecretResolver = Callable[[str], Awaitable[str | None]]


@dataclass
class SignedIdentity:
    key_id: str
    user_id: str
    user_name: str
    nonce: str


def require_signature(
    secret_resolver: SecretResolver,
    *,
    nonce_store: NonceStore | None = None,
    tolerance_seconds: int = 300,
) -> Callable[[Request], Awaitable[SignedIdentity]]:
    """FastAPI 依赖工厂：校验服务间签名。

    secret_resolver：按 key_id 查密钥（配置或数据库），查不到返回 None。
    验签失败统一 401，不泄露原因；原因写日志由调用方决定。
    """

    async def dependency(request: Request) -> SignedIdentity:
        headers = {key.lower(): value for key, value in request.headers.items()}
        key_id = headers.get("x-sai-key-id", "")
        if not key_id:
            raise Unauthenticated("缺少签名头")
        secret = await secret_resolver(key_id)
        if not secret:
            raise Unauthenticated("未知签名主体")
        body = await request.body()
        path = request.url.path

        try:
            # nonce 检查在验签通过后单独 await（PgNonceStore.seen 是原子 check-and-insert）
            info = verify_headers(
                secret,
                headers,
                request.method,
                path,
                body,
                tolerance_seconds=tolerance_seconds,
            )
        except SignatureError as exc:
            raise Unauthenticated("签名无效") from exc

        if nonce_store is not None and await nonce_store.seen(key_id, info["nonce"]):
            raise Unauthenticated("签名无效")

        return SignedIdentity(
            key_id=info["key_id"],
            user_id=info["user_id"],
            user_name=info["user_name"],
            nonce=info["nonce"],
        )

    return dependency
