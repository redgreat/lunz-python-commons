"""分页：offset 分页参数与统一分页响应。"""

from __future__ import annotations

from typing import TypeVar

from pydantic import BaseModel, Field

from fastapi import Query

T = TypeVar("T")

MAX_PAGE_SIZE = 200


class PageParams:
    """FastAPI 依赖：`params: PageParams = Depends()`。页码从 1 开始。"""

    def __init__(
        self,
        page: int = Query(1, ge=1, description="页码"),
        size: int = Query(20, ge=1, le=MAX_PAGE_SIZE, description="每页条数"),
    ) -> None:
        self.page = page
        self.size = size

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.size

    @property
    def limit(self) -> int:
        return self.size


class PageResult[T](BaseModel):
    items: list[T]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    size: int = Field(ge=1)

    @property
    def pages(self) -> int:
        return (self.total + self.size - 1) // self.size if self.size else 0
