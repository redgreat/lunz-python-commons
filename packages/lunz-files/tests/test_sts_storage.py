"""lunz-files STS OSS 存储测试：token/STS 缓存刷新、凭证组装、Storage 协议委托。"""

from __future__ import annotations

import time
from datetime import UTC
from typing import Any

import pytest
from lunz.files import StorageError, StsOssStorage


def make_storage(**overrides: Any) -> StsOssStorage:
    kwargs: dict[str, Any] = {
        "identity_url": "https://id.example/connect/token",
        "client_id": "cid",
        "client_secret": "secret",
        "scope": "sre-service-api",
        "sts_url": "https://sre.example/api/v1/buckets/sts",
        "bucket": "bucket-x",
        "app_code": "app-1",
    }
    kwargs.update(overrides)
    return StsOssStorage(**kwargs)


class FakeBucket:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.signed: list[tuple[str, str, int]] = []

    def put_object(self, key: str, data: bytes, headers: dict[str, str] | None = None) -> None:
        self.objects[key] = data

    def get_object(self, key: str) -> Any:
        if key not in self.objects:
            raise KeyError(key)

        class _Result:
            def __init__(self, payload: bytes) -> None:
                self._payload = payload

            def read(self) -> bytes:
                return self._payload

        return _Result(self.objects[key])

    def delete_object(self, key: str) -> None:
        self.objects.pop(key, None)

    def sign_url(self, method: str, key: str, ttl: int) -> str:
        self.signed.append((method, key, ttl))
        return f"https://oss.example/{key}?sig=fake&ttl={ttl}"


def stub_credentials(
    storage: StsOssStorage,
    monkeypatch: pytest.MonkeyPatch,
    *,
    sts_expiration: str | None = None,
) -> dict[str, int]:
    """桩掉 HTTP 与 oss2，返回调用计数。"""
    counts = {"token": 0, "sts": 0}
    bucket = FakeBucket()
    sts_payload: dict[str, Any] = {
        "sts_AccessId": "STS.123",
        "sts_AccessKeySecret": "sekret",
        "securityToken": "token-xyz",
        "endpoint": "https://oss-cn-test.aliyuncs.com",
    }
    if sts_expiration:
        sts_payload["Expiration"] = sts_expiration

    async def fake_token(self: StsOssStorage) -> str:
        counts["token"] += 1
        self._token = "tok"
        self._token_expire_at = time.time() + 3600
        return "tok"

    async def fake_sts(self: StsOssStorage) -> dict[str, Any]:
        counts["sts"] += 1
        expire = time.time() + 3600
        if sts_expiration:
            from datetime import datetime, timedelta

            expire = (datetime.now(UTC) + timedelta(hours=2)).timestamp()
        self._sts = dict(sts_payload)
        self._sts_expire_at = expire
        return self._sts

    monkeypatch.setattr(StsOssStorage, "_access_token", fake_token)
    monkeypatch.setattr(StsOssStorage, "_sts_credentials", fake_sts)
    monkeypatch.setattr(StsOssStorage, "_oss_bucket", lambda self: _async_return(bucket))
    return counts


async def _async_return(value: Any) -> Any:
    return value


class TestStsOssStorage:
    def test_missing_config_rejected(self) -> None:
        with pytest.raises(StorageError, match="STS OSS 配置不完整"):
            StsOssStorage(
                identity_url="",
                client_id="c",
                client_secret="s",
                scope="sc",
                sts_url="u",
                bucket="b",
                app_code="a",
            )

    async def test_put_get_delete_roundtrip(self, monkeypatch: pytest.MonkeyPatch) -> None:
        storage = make_storage()
        stub_credentials(storage, monkeypatch)
        assert await storage.put(key="k/1.bin", data=b"hello", content_type="text/plain") == "k/1.bin"
        assert await storage.get(key="k/1.bin") == b"hello"
        await storage.delete(key="k/1.bin")
        with pytest.raises(StorageError):
            await storage.get(key="k/1.bin")

    async def test_signed_url_delegates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        storage = make_storage()
        stub_credentials(storage, monkeypatch)
        url = await storage.signed_url(key="k/2.png", ttl_seconds=600)
        assert "k/2.png" in url and "ttl=600" in url

    async def test_empty_key_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        storage = make_storage()
        stub_credentials(storage, monkeypatch)
        with pytest.raises(StorageError, match="object key"):
            await storage.put(key="  ", data=b"x")

    def test_token_request_shape(self) -> None:
        """_post_form/_post_json 的请求构造：form 编码 vs JSON + Bearer。"""
        storage = make_storage()
        captured: list[Any] = []

        class _Resp:
            def __enter__(self) -> _Resp:
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def read(self) -> bytes:
                return b'{"access_token": "t", "expires_in": 3600}'

        def fake_urlopen(request: Any, timeout: float) -> _Resp:
            captured.append((request, timeout))
            return _Resp()

        import urllib.request

        original = urllib.request.urlopen
        urllib.request.urlopen = fake_urlopen  # type: ignore[assignment]
        try:
            out = storage._post_form("https://id.example/token", {"grant_type": "client_credentials"})
        finally:
            urllib.request.urlopen = original  # type: ignore[assignment]
        assert out["access_token"] == "t"
        request = captured[0][0]
        assert request.headers["Content-type"] == "application/x-www-form-urlencoded"

    async def test_token_cached(self, monkeypatch: pytest.MonkeyPatch) -> None:
        storage = make_storage()
        calls = {"n": 0}

        def fake_post_form(url: str, fields: dict[str, str]) -> dict[str, Any]:
            calls["n"] += 1
            return {"access_token": "tok", "expires_in": 3600}

        monkeypatch.setattr(storage, "_post_form", fake_post_form)
        assert await storage._access_token() == "tok"
        assert await storage._access_token() == "tok"
        assert calls["n"] == 1

    async def test_sts_cached_and_payload(self, monkeypatch: pytest.MonkeyPatch) -> None:
        storage = make_storage()
        calls = {"token": 0, "sts": 0, "last_payload": None}

        async def fake_token(self: StsOssStorage) -> str:
            calls["token"] += 1
            return "tok"

        def fake_post_json(url: str, payload: dict[str, Any], bearer: str) -> dict[str, Any]:
            calls["sts"] += 1
            calls["last_payload"] = payload
            assert bearer == "tok"
            return {
                "sts": {
                    "sts_AccessId": "A",
                    "sts_AccessKeySecret": "B",
                    "securityToken": "C",
                    "endpoint": "https://ep",
                }
            }

        monkeypatch.setattr(StsOssStorage, "_access_token", fake_token)
        monkeypatch.setattr(storage, "_post_json", fake_post_json)
        sts1 = await storage._sts_credentials()
        sts2 = await storage._sts_credentials()
        assert sts1 is sts2
        assert calls["sts"] == 1
        assert calls["last_payload"] == {"bucketName": "bucket-x", "appCode": "app-1"}

    async def test_sts_missing_field_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        storage = make_storage()

        async def fake_token(self: StsOssStorage) -> str:
            return "tok"

        def fake_post_json(url: str, payload: dict[str, Any], bearer: str) -> dict[str, Any]:
            return {"sts": {"sts_AccessId": "A"}}  # 缺字段

        monkeypatch.setattr(StsOssStorage, "_access_token", fake_token)
        monkeypatch.setattr(storage, "_post_json", fake_post_json)
        with pytest.raises(StorageError, match="endpoint|字段"):
            await storage._oss_bucket()
