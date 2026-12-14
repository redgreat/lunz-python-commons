"""存储抽象：本地文件系统与阿里云 OSS 统一接口。

`oss2` 为同步 SDK，OSS 实现用 asyncio.to_thread 包装不阻塞事件循环。
签名 URL 带时效；不依赖 bucket 公共读。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import os
import tempfile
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
            import oss2  # type: ignore[import-not-found]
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
