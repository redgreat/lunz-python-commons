"""lunz-fastapi 单元测试。"""

from __future__ import annotations

import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from lunz.core.errors import NotFound, RateLimited
from lunz.fastapi import (
    PageParams,
    PageResult,
    RequestContextMiddleware,
    build_health_router,
    clear_probes,
    content_disposition,
    install_error_handlers,
    register_probe,
)
from pydantic import BaseModel


@pytest.fixture()
def app() -> FastAPI:
    clear_probes()
    application = FastAPI()
    install_error_handlers(application)
    application.add_middleware(RequestContextMiddleware)
    application.include_router(build_health_router())

    @application.get("/boom")
    async def boom() -> None:
        raise NotFound("东西不存在")

    @application.get("/limited")
    async def limited() -> None:
        raise RateLimited(retry_after=5)

    class In(BaseModel):
        name: str

    @application.post("/validate")
    async def validate(payload: In) -> dict:
        return {"ok": True}

    @application.get("/crash")
    async def crash() -> None:
        raise RuntimeError("unexpected")

    @application.get("/paged")
    async def paged(params: PageParams = Depends()) -> dict:
        return {"offset": params.offset, "limit": params.limit}

    return application


@pytest.fixture()
def client(app: FastAPI) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


def test_api_error_contract(client: TestClient) -> None:
    response = client.get("/boom")
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["message"] == "东西不存在"
    assert body["error"]["request_id"]
    assert response.headers["X-Request-Id"] == body["error"]["request_id"]


def test_request_id_passthrough(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-Id": "11111111-1111-7111-8111-111111111111"})
    assert response.headers["X-Request-Id"] == "11111111-1111-7111-8111-111111111111"


def test_rate_limited_retry_header(client: TestClient) -> None:
    response = client.get("/limited")
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "5"


def test_validation_error(client: TestClient) -> None:
    response = client.post("/validate", json={})
    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "VALIDATION_FAILED"
    assert body["error"]["details"]["fields"]  # 字段名随 FastAPI 参数绑定形态，非空即可


def test_unhandled_error_no_leak(client: TestClient) -> None:
    response = client.get("/crash")
    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "INTERNAL_ERROR"
    assert "unexpected" not in str(body)


def test_health(client: TestClient) -> None:
    assert client.get("/health").status_code == 200


def test_ready_all_ok(client: TestClient) -> None:
    register_probe("pg", lambda: (True, ""))
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json()["probes"]["pg"] is True


def test_ready_failure(client: TestClient) -> None:
    register_probe("pg", lambda: (False, "连接失败"))
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json()["failures"]["pg"] == "连接失败"


def test_paging_params(client: TestClient) -> None:
    response = client.get("/paged?page=3&size=20")
    assert response.json() == {"offset": 40, "limit": 20}
    assert client.get("/paged?page=1&size=500").status_code == 422


def test_page_result() -> None:
    result = PageResult[int](items=[1], total=21, page=1, size=20)
    assert result.pages == 2


def test_content_disposition_chinese() -> None:
    header = content_disposition("附件 报表.xlsx")
    assert "filename*=UTF-8''" in header
    assert "%E9%99%84%E4%BB%B6" in header
