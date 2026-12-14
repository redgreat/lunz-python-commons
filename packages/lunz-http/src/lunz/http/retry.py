"""重试策略：幂等 GET 自动重试，写操作默认不重试（防双写）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypeVar, cast

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

T = TypeVar("T")

RETRYABLE_EXCEPTIONS = (httpx.TransportError, httpx.TimeoutException)


def is_retryable_status(status_code: int) -> bool:
    return status_code in (408, 429, 502, 503, 504)


async def with_retry[T](
    func: Callable[[], Awaitable[T]],
    *,
    attempts: int = 3,
    min_wait: float = 0.2,
    max_wait: float = 2.0,
    retry_on_result: Callable[[T], bool] | None = None,
) -> T:
    """对异步调用做指数退避 + 抖动重试。

    - 默认只对传输层异常重试；`retry_on_result` 可对结果（如 httpx.Response）判断是否重试；
    - 最后一次失败原样抛出，不包装。
    """
    if attempts < 1:
        raise ValueError("attempts 必须 >= 1")

    class _ResultRetry(Exception):
        def __init__(self, result: Any) -> None:
            self.result = result

    async def invoke() -> T:
        result = await func()
        if retry_on_result is not None and retry_on_result(result):
            raise _ResultRetry(result)
        return result

    async for attempt in AsyncRetrying(
        stop=stop_after_attempt(attempts),
        wait=wait_exponential_jitter(initial=min_wait, max=max_wait),
        retry=retry_if_exception_type((*RETRYABLE_EXCEPTIONS, _ResultRetry)),
        reraise=True,
    ):
        with attempt:
            try:
                return await invoke()
            except _ResultRetry as exc:
                if attempt.retry_state.attempt_number >= attempts:
                    return cast(T, exc.result)
                raise
    raise RuntimeError("unreachable")


def retryable_response(response: httpx.Response) -> bool:
    """供 retry_on_result 使用：状态码可重试时返回 True。"""
    return is_retryable_status(response.status_code)
