"""lunz-files 测试：校验策略、本地存储、附件生命周期。"""

from __future__ import annotations

import time

import pytest
from lunz.core.errors import NotFound, PayloadTooLarge, ValidationFailed
from lunz.files import (
    FileService,
    InMemoryMetadataStore,
    LocalStorage,
    StorageError,
    UploadPolicy,
    decode_data_url,
    file_extension,
    object_key,
    validate_upload,
)

PDF_BYTES = b"%PDF-1.4 fake content for testing"
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class TestValidation:
    def test_pdf_ok(self) -> None:
        assert validate_upload(filename="a.pdf", data=PDF_BYTES, content_type="application/pdf") == ".pdf"

    def test_extension_rejected(self) -> None:
        with pytest.raises(ValidationFailed):
            validate_upload(filename="evil.exe", data=b"MZ" + b"\x00" * 100)

    def test_too_large(self) -> None:
        policy = UploadPolicy(max_bytes=10)
        with pytest.raises(PayloadTooLarge):
            validate_upload(filename="a.pdf", data=PDF_BYTES * 10, policy=policy)

    def test_magic_mismatch_rejected(self) -> None:
        # 扩展名 pdf 但内容不是 PDF
        with pytest.raises(ValidationFailed):
            validate_upload(filename="a.pdf", data=b"not a pdf at all........")

    def test_mime_mismatch_rejected(self) -> None:
        with pytest.raises(ValidationFailed):
            validate_upload(filename="a.pdf", data=PDF_BYTES, content_type="image/png")

    def test_empty_file_rejected(self) -> None:
        with pytest.raises(ValidationFailed):
            validate_upload(filename="a.pdf", data=b"")

    def test_extension_extract(self) -> None:
        assert file_extension("x.y.PDF") == ".pdf"
        assert file_extension("noext") == ""


class TestLocalStorage:
    async def test_roundtrip(self, tmp_path) -> None:
        storage = LocalStorage(tmp_path)
        key = object_key(prefix="files", digest="ab" * 32, filename="a.pdf")
        await storage.put(key=key, data=PDF_BYTES)
        assert await storage.get(key=key) == PDF_BYTES
        url = await storage.signed_url(key=key)
        assert url.startswith("file://")
        await storage.delete(key=key)
        with pytest.raises(StorageError):
            await storage.get(key=key)

    async def test_path_traversal_blocked(self, tmp_path) -> None:
        storage = LocalStorage(tmp_path)
        with pytest.raises(StorageError):
            await storage.put(key="../evil.txt", data=b"x")

    async def test_delete_idempotent(self, tmp_path) -> None:
        storage = LocalStorage(tmp_path)
        await storage.delete(key="nonexistent.bin")  # 不抛


class TestFileService:
    async def test_upload_bind_read_delete(self, tmp_path) -> None:
        service = FileService(LocalStorage(tmp_path), InMemoryMetadataStore())
        meta = await service.upload(
            filename="contract.pdf", data=PDF_BYTES, content_type="application/pdf", uploaded_by="u1"
        )
        assert meta.biz_type == ""
        assert meta.size == len(PDF_BYTES)
        # 绑定
        bound = await service.bind(meta.file_id, "contract", "C-001", operator="u1")
        assert bound.biz_type == "contract"
        # 读取
        got_meta, data = await service.read(meta.file_id)
        assert data == PDF_BYTES
        assert got_meta.filename == "contract.pdf"
        # 解绑 + 删除
        await service.unbind(meta.file_id)
        await service.delete(meta.file_id)
        with pytest.raises(NotFound):
            await service.read(meta.file_id)

    async def test_bind_missing_raises(self, tmp_path) -> None:
        service = FileService(LocalStorage(tmp_path), InMemoryMetadataStore())
        with pytest.raises(NotFound):
            await service.bind("no-such-id", "t", "1")

    async def test_purge_unbound(self, tmp_path) -> None:
        store = InMemoryMetadataStore()
        service = FileService(LocalStorage(tmp_path), store)
        meta = await service.upload(filename="orphan.pdf", data=PDF_BYTES)
        # 人工把 created_at 推到两天前
        store._items[meta.file_id].created_at = time.time() - 2 * 86400
        purged = await service.purge_unbound(older_than_seconds=86400)
        assert purged == 1
        assert await store.get(meta.file_id) is None

    async def test_bound_not_purged(self, tmp_path) -> None:
        store = InMemoryMetadataStore()
        service = FileService(LocalStorage(tmp_path), store)
        meta = await service.upload(filename="bound.pdf", data=PDF_BYTES)
        await service.bind(meta.file_id, "biz", "1")
        store._items[meta.file_id].created_at = time.time() - 2 * 86400
        purged = await service.purge_unbound(older_than_seconds=86400)
        assert purged == 0


class TestDataUrl:
    def test_base64(self) -> None:
        import base64

        payload = base64.b64encode(b"hello").decode()
        data, content_type = decode_data_url(f"data:text/plain;base64,{payload}")
        assert data == b"hello"
        assert content_type == "text/plain"
