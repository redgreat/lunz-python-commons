"""健康检查：`/health` 进程存活；`/ready` 聚合依赖探测，任一失败返回 503（不降级）。"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

ProbeResult = tuple[bool, str]
ProbeFunc = Callable[[], Awaitable[ProbeResult] | ProbeResult]

_probes: dict[str, ProbeFunc] = {}


def register_probe(name: str, func: ProbeFunc) -> None:
    """注册就绪探测；服务启动时调用。func 返回 (是否就绪, 失败原因)。"""
    _probes[name] = func


def clear_probes() -> None:
    _probes.clear()


def probe_names() -> list[str]:
    return sorted(_probes)


async def run_probes(timeout: float = 2.0) -> dict[str, ProbeResult]:  # noqa: ASYNC109
    async def run_one(name: str, func: ProbeFunc) -> tuple[str, ProbeResult]:
        try:
            result = func()
            if inspect.isawaitable(result):
                result = await asyncio.wait_for(result, timeout=timeout)
            return name, result
        except (TimeoutError, Exception) as exc:  # noqa: BLE001 - 就绪探测不抛出
            return name, (False, f"{type(exc).__name__}")

    pairs = await asyncio.gather(*(run_one(name, func) for name, func in _probes.items()))
    return dict(pairs)


def build_health_router() -> APIRouter:
    router = APIRouter()

    @router.get("/health", include_in_schema=False)
    async def health() -> dict[str, str]:
        return {"status": "up"}

    @router.get("/ready", include_in_schema=False)
    async def ready() -> JSONResponse:
        results = await run_probes()
        failures = {name: reason for name, (ok, reason) in results.items() if not ok}
        status_code = 200 if not failures else 503
        payload: dict[str, Any] = {
            "status": "ready" if not failures else "not_ready",
            "probes": {name: ok for name, (ok, _) in results.items()},
        }
        if failures:
            payload["failures"] = failures
        return JSONResponse(status_code=status_code, content=payload)

    return router
