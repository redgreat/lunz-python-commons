"""存储抽象：本地文件系统与阿里云 OSS 统一接口。

`oss2` 为同步 SDK，OSS 实现用 asyncio.to_thread 包装不阻塞事件循环。
签名 URL 带时效；不依赖 bucket 公共读。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol


class StorageError(RuntimeError):
    """存储层失败统一错误。"""


class Storage(Protocol):
    async def put(self, *, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        """写入对象，返回存储内定位符（未必是 URL）。"""
        ...

    async def get(self, *, key: str) -> bytes:
        """读取对象。不存在抛 StorageError。"""
        ...

    async def delete(self, *, key: str) -> None:
        """删除对象；不存在不视为错误。"""
        ...

    async def signed_url(self, *, key: str, ttl_seconds: int = 3600) -> str:
        """可访问 URL。本地存储返回 file:// 或 raise——调用方应知道部署形态。"""
        ...


def object_key(*, prefix: str, digest: str, filename: str) -> str:
    """规范化对象键：prefix/digest前2位/digest-安全文件名。"""
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in filename)[:80]
    return f"{prefix.strip('/')}/{digest[:2]}/{digest}-{safe}"


def content_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class LocalStorage:
    """本地文件系统存储：开发 / 单机部署用。signed_url 返回 file:// 路径。"""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        # 防目录穿越：规范化后必须仍在 root 下
        path = (self.root / key).resolve()
        if not str(path).startswith(str(self.root.resolve())):
            raise StorageError("非法对象键")
        return path

    async def put(self, *, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # 原子写：临时文件 + rename，避免半截文件
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        return key

    async def get(self, *, key: str) -> bytes:
        path = self._path(key)
        if not path.exists():
            raise StorageError(f"对象不存在：{key}")
        return path.read_bytes()

    async def delete(self, *, key: str) -> None:
        path = self._path(key)
        with contextlib.suppress(FileNotFoundError):
            path.unlink()

    async def signed_url(self, *, key: str, ttl_seconds: int = 3600) -> str:
        path = self._path(key)
        if not path.exists():
            raise StorageError(f"对象不存在：{key}")
        return path.as_uri()


class AliyunOssStorage:
    """阿里云 OSS：上传 / 读取 / 删除 / 签名 URL。惰性构造 bucket，错误统一 StorageError。"""

    def __init__(
        self,
        *,
        access_key_id: str,
        access_key_secret: str,
        endpoint: str,
        bucket: str,
    ) -> None:
        try:
            import oss2  # type: ignore[import-untyped]
        except ImportError as exc:
            raise StorageError("未安装 oss2：pip install lunz-files[oss]") from exc
        self._oss2 = oss2
        self._auth = oss2.Auth(access_key_id, access_key_secret)
        self._endpoint = endpoint
        self._bucket_name = bucket
        self._bucket = None

    def _get_bucket(self) -> Any:
        if self._bucket is None:
            self._bucket = self._oss2.Bucket(self._auth, self._endpoint, self._bucket_name)
        return self._bucket

    async def put(self, *, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        if not key.strip():
            raise StorageError("object key 不能为空")
        bucket = self._get_bucket()

        def _put() -> str:
            bucket.put_object(key, data, headers={"Content-Type": content_type})
            return key

        try:
            return await asyncio.to_thread(_put)
        except Exception as exc:
            raise StorageError(f"对象上传失败：{exc}") from exc

    async def get(self, *, key: str) -> bytes:
        bucket = self._get_bucket()

        def _get() -> bytes:
            result = bucket.get_object(key)
            data: bytes = result.read()
            return data

        try:
            return await asyncio.to_thread(_get)
        except Exception as exc:
            raise StorageError(f"对象读取失败：{exc}") from exc

    async def delete(self, *, key: str) -> None:
        bucket = self._get_bucket()

        def _delete() -> None:
            with contextlib.suppress(Exception):
                # 删除幂等，对象不存在不算错
                bucket.delete_object(key)

        await asyncio.to_thread(_delete)

    async def signed_url(self, *, key: str, ttl_seconds: int = 3600) -> str:
        bucket = self._get_bucket()

        def _sign() -> str:
            url: str = bucket.sign_url("GET", key, ttl_seconds)
            return url

        try:
            return await asyncio.to_thread(_sign)
        except Exception as exc:
            raise StorageError(f"签名 URL 生成失败：{exc}") from exc


class StsOssStorage:
    """STS 临时凭证模式 OSS（公司 sre-open-api）：身份中心换 token → buckets/sts 换 STS → oss2.StsAuth 上传。

    公司内网 OSS 不发长效 AK/SK，统一经内部平台签发带时效的 STS 凭证；
    token / STS 均带缓存并在到期前主动刷新，signed_url 用 STS 自签（与 AliyunOssStorage 行为一致）。
    """

    _TOKEN_REFRESH_MARGIN = 30.0
    _STS_REFRESH_MARGIN = 60.0
    _STS_FALLBACK_TTL = 3600.0

    def __init__(
        self,
        *,
        identity_url: str,
        client_id: str,
        client_secret: str,
        scope: str,
        sts_url: str,
        bucket: str,
        app_code: str,
        request_timeout: float = 30.0,
    ) -> None:
        required = {
            "identity_url": identity_url,
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": scope,
            "sts_url": sts_url,
            "bucket": bucket,
            "app_code": app_code,
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise StorageError(f"STS OSS 配置不完整：{', '.join(missing)}")
        self._identity_url = identity_url
        self._client_id = client_id
        self._client_secret = client_secret
        self._scope = scope
        self._sts_url = sts_url
        self._bucket_name = bucket
        self._app_code = app_code
        self._request_timeout = request_timeout
        self._token: str | None = None
        self._token_expire_at = 0.0
        self._sts: dict[str, Any] | None = None
        self._sts_expire_at = 0.0
        self._bucket_obj: Any = None
        self._bucket_sts: dict[str, Any] | None = None

    # ---- 凭证获取（同步 HTTP，调用方经 to_thread 包装） ----

    def _post_form(self, url: str, fields: dict[str, str]) -> dict[str, Any]:
        body = urllib.parse.urlencode(fields).encode()
        request = urllib.request.Request(  # noqa: S310 - URL 来自部署配置，非用户输入
            url,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        return self._post(request, url)

    def _post_json(self, url: str, payload: dict[str, Any], bearer: str) -> dict[str, Any]:
        body = json.dumps(payload).encode()
        request = urllib.request.Request(  # noqa: S310 - URL 来自部署配置，非用户输入
            url,
            data=body,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {bearer}"},
            method="POST",
        )
        return self._post(request, url)

    def _post(self, request: urllib.request.Request, url: str) -> dict[str, Any]:
        try:
            with urllib.request.urlopen(  # noqa: S310 - URL 来自部署配置，非用户输入
                request, timeout=self._request_timeout
            ) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300]
            raise StorageError(f"OSS 服务请求失败 {url}：HTTP {exc.code} {detail!r}") from exc
        except OSError as exc:
            raise StorageError(f"OSS 服务不可达 {url}：{exc}") from exc
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise StorageError(f"OSS 服务返回非 JSON：{url}") from exc
        if not isinstance(data, dict):
            raise StorageError(f"OSS 服务返回格式异常：{url}")
        return data

    async def _access_token(self) -> str:
        if self._token and time.time() < self._token_expire_at - self._TOKEN_REFRESH_MARGIN:
            return self._token
        data = await asyncio.to_thread(
            self._post_form,
            self._identity_url,
            {
                "grant_type": "client_credentials",
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "scope": self._scope,
            },
        )
        token = data.get("access_token")
        if not isinstance(token, str) or not token:
            raise StorageError("身份中心未返回 access_token")
        try:
            expires_in = int(data.get("expires_in") or 3600)
        except (TypeError, ValueError):
            expires_in = 3600
        self._token = token
        self._token_expire_at = time.time() + max(expires_in, 60)
        return token

    @staticmethod
    def _sts_ttl(sts: dict[str, Any]) -> float:
        """解析 STS 过期时间；无 Expiration 字段时按 1 小时保守刷新。"""
        raw = sts.get("Expiration") or sts.get("expiration")
        if isinstance(raw, str) and raw.strip():
            try:
                expire_at = datetime.fromisoformat(raw.strip().replace("Z", "+00:00")).timestamp()
                remain = expire_at - time.time()
                if remain > 120:
                    return min(remain, 86400.0)
            except ValueError:
                pass
        return StsOssStorage._STS_FALLBACK_TTL

    async def _sts_credentials(self) -> dict[str, Any]:
        if self._sts and time.time() < self._sts_expire_at - self._STS_REFRESH_MARGIN:
            return self._sts
        token = await self._access_token()
        data = await asyncio.to_thread(
            self._post_json,
            self._sts_url,
            {"bucketName": self._bucket_name, "appCode": self._app_code},
            token,
        )
        sts = data.get("sts")
        if not isinstance(sts, dict) or not sts:
            raise StorageError("STS 服务未返回 sts 凭证")
        self._sts = sts
        self._sts_expire_at = time.time() + self._sts_ttl(sts)
        return sts

    async def _oss_bucket(self) -> Any:
        sts = await self._sts_credentials()
        if self._bucket_obj is None or self._bucket_sts is not sts:
            try:
                import oss2
            except ImportError as exc:
                raise StorageError("未安装 oss2：pip install lunz-files[oss]") from exc
            try:
                auth = oss2.StsAuth(
                    sts["sts_AccessId"],
                    sts["sts_AccessKeySecret"],
                    sts["securityToken"],
                )
                endpoint = sts.get("endpoint")
                if not isinstance(endpoint, str) or not endpoint:
                    raise StorageError("STS 凭证缺少 endpoint")
                self._bucket_obj = oss2.Bucket(auth, endpoint, self._bucket_name)
            except KeyError as exc:
                raise StorageError(f"STS 凭证字段缺失：{exc}") from exc
            self._bucket_sts = sts
        return self._bucket_obj

    # ---- Storage 协议 ----

    async def put(self, *, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        if not key.strip():
            raise StorageError("object key 不能为空")
        bucket = await self._oss_bucket()

        def _put() -> str:
            bucket.put_object(key, data, headers={"Content-Type": content_type})
            return key

        try:
            return await asyncio.to_thread(_put)
        except StorageError:
            raise
        except Exception as exc:
            raise StorageError(f"对象上传失败：{exc}") from exc

    async def get(self, *, key: str) -> bytes:
        bucket = await self._oss_bucket()

        def _get() -> bytes:
            result = bucket.get_object(key)
            data: bytes = result.read()
            return data

        try:
            return await asyncio.to_thread(_get)
        except Exception as exc:
            raise StorageError(f"对象读取失败：{exc}") from exc

    async def delete(self, *, key: str) -> None:
        bucket = await self._oss_bucket()

        def _delete() -> None:
            with contextlib.suppress(Exception):
                bucket.delete_object(key)

        await asyncio.to_thread(_delete)

    async def signed_url(self, *, key: str, ttl_seconds: int = 3600) -> str:
        bucket = await self._oss_bucket()

        def _sign() -> str:
            url: str = bucket.sign_url("GET", key, ttl_seconds)
            return url

        try:
            return await asyncio.to_thread(_sign)
        except Exception as exc:
            raise StorageError(f"签名 URL 生成失败：{exc}") from exc


def decode_data_url(data_url: str) -> tuple[bytes, str]:
    """解析 data URL（agent 附件常用）：返回 (bytes, content_type)。"""
    if not data_url.startswith("data:"):
        raise StorageError("不是合法 data URL")
    header, _, payload = data_url[5:].partition(",")
    content_type = header.split(";")[0] or "application/octet-stream"
    if ";base64" in header:
        return base64.b64decode(payload), content_type
    from urllib.parse import unquote_to_bytes

    return unquote_to_bytes(payload), content_type
