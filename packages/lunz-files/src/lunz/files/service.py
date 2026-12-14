"""附件服务：上传（校验+存储+元数据）、绑定 / 解绑、读取、访问日志钩子。

设计：
- 附件先上传为「未绑定」状态，业务提交时 bind 到业务实体（biz_type/biz_id）；
- 未绑定附件由后台任务定期清理（钩子由使用方实现）；
- 访问日志通过 AccessLogger 协议注入（落库 / 打日志由使用方决定）；
- 元数据存储由 MetadataStore 协议抽象，使用方映射到自己表结构。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from lunz.core.errors import NotFound
from lunz.files.storage import Storage, content_digest, object_key
from lunz.files.validation import UploadPolicy, validate_upload


@dataclass
class FileMeta:
    file_id: str
    filename: str
    content_type: str
    size: int
    digest: str
    storage_key: str
    extension: str
    biz_type: str = ""
    biz_id: str = ""
    uploaded_by: str = ""
    created_at: float = 0.0


class MetadataStore(Protocol):
    """附件元数据存储抽象（使用方实现，通常映射到自己 PG 表）。"""

    async def insert(self, meta: FileMeta) -> None: ...

    async def get(self, file_id: str) -> FileMeta | None: ...

    async def bind(self, file_id: str, biz_type: str, biz_id: str) -> bool: ...

    async def unbind(self, file_id: str) -> bool: ...

    async def delete(self, file_id: str) -> None: ...

    async def list_unbound_before(self, timestamp: float, limit: int = 100) -> list[FileMeta]: ...


class AccessLogger(Protocol):
    async def log(self, *, file_id: str, action: str, operator: str, detail: dict[str, Any] | None = None) -> None: ...


class InMemoryMetadataStore:
    """测试 / 开发用内存实现。"""

    def __init__(self) -> None:
        self._items: dict[str, FileMeta] = {}

    async def insert(self, meta: FileMeta) -> None:
        self._items[meta.file_id] = meta

    async def get(self, file_id: str) -> FileMeta | None:
        return self._items.get(file_id)

    async def bind(self, file_id: str, biz_type: str, biz_id: str) -> bool:
        meta = self._items.get(file_id)
        if meta is None:
            return False
        meta.biz_type = biz_type
        meta.biz_id = biz_id
        return True

    async def unbind(self, file_id: str) -> bool:
        meta = self._items.get(file_id)
        if meta is None:
            return False
        meta.biz_type = ""
        meta.biz_id = ""
        return True

    async def delete(self, file_id: str) -> None:
        self._items.pop(file_id, None)

    async def list_unbound_before(self, timestamp: float, limit: int = 100) -> list[FileMeta]:
        out = [meta for meta in self._items.values() if not meta.biz_type and meta.created_at < timestamp]
        return out[:limit]


class FileService:
    def __init__(
        self,
        storage: Storage,
        metadata: MetadataStore,
        *,
        policy: UploadPolicy | None = None,
        access_logger: AccessLogger | None = None,
        key_prefix: str = "files",
    ) -> None:
        self.storage = storage
        self.metadata = metadata
        self.policy = policy or UploadPolicy()
        self.access_logger = access_logger
        self.key_prefix = key_prefix

    async def upload(
        self,
        *,
        filename: str,
        data: bytes,
        content_type: str = "",
        uploaded_by: str = "",
    ) -> FileMeta:
        ext = validate_upload(filename=filename, data=data, content_type=content_type, policy=self.policy)
        digest = content_digest(data)
        key = object_key(prefix=self.key_prefix, digest=digest, filename=filename)
        await self.storage.put(key=key, data=data, content_type=content_type or "application/octet-stream")
        meta = FileMeta(
            file_id=uuid.uuid4().hex,
            filename=filename,
            content_type=content_type or "application/octet-stream",
            size=len(data),
            digest=digest,
            storage_key=key,
            extension=ext,
            uploaded_by=uploaded_by,
            created_at=time.time(),
        )
        await self.metadata.insert(meta)
        await self._log(meta.file_id, "upload", uploaded_by, {"filename": filename, "size": len(data)})
        return meta

    async def bind(self, file_id: str, biz_type: str, biz_id: str, *, operator: str = "") -> FileMeta:
        meta = await self._must_get(file_id)
        done = await self.metadata.bind(file_id, biz_type, biz_id)
        if not done:
            raise NotFound(f"附件 {file_id} 不存在")
        await self._log(file_id, "bind", operator, {"biz_type": biz_type, "biz_id": biz_id})
        return await self._must_get(file_id) if meta else meta

    async def unbind(self, file_id: str, *, operator: str = "") -> None:
        done = await self.metadata.unbind(file_id)
        if not done:
            raise NotFound(f"附件 {file_id} 不存在")
        await self._log(file_id, "unbind", operator)

    async def read(self, file_id: str, *, operator: str = "") -> tuple[FileMeta, bytes]:
        meta = await self._must_get(file_id)
        data = await self.storage.get(key=meta.storage_key)
        await self._log(file_id, "read", operator)
        return meta, data

    async def signed_url(self, file_id: str, *, ttl_seconds: int = 3600, operator: str = "") -> str:
        meta = await self._must_get(file_id)
        url = await self.storage.signed_url(key=meta.storage_key, ttl_seconds=ttl_seconds)
        await self._log(file_id, "sign_url", operator, {"ttl": ttl_seconds})
        return url

    async def delete(self, file_id: str, *, operator: str = "") -> None:
        meta = await self._must_get(file_id)
        await self.storage.delete(key=meta.storage_key)
        await self.metadata.delete(file_id)
        await self._log(file_id, "delete", operator)

    async def purge_unbound(self, *, older_than_seconds: float = 86400, limit: int = 100) -> int:
        """清理超时未绑定附件（后台任务调用）。"""
        cutoff = time.time() - older_than_seconds
        items = await self.metadata.list_unbound_before(cutoff, limit)
        for meta in items:
            await self.storage.delete(key=meta.storage_key)
            await self.metadata.delete(meta.file_id)
        return len(items)

    async def _must_get(self, file_id: str) -> FileMeta:
        meta = await self.metadata.get(file_id)
        if meta is None:
            raise NotFound(f"附件 {file_id} 不存在")
        return meta

    async def _log(self, file_id: str, action: str, operator: str, detail: dict[str, Any] | None = None) -> None:
        if self.access_logger is not None:
            await self.access_logger.log(file_id=file_id, action=action, operator=operator, detail=detail)
