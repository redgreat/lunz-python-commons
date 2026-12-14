"""FastAPI 集成：统一错误处理、请求上下文中间件、健康检查、分页、下载。"""

from __future__ import annotations

from lunz.fastapi.download import content_disposition, download_response
from lunz.fastapi.errors import install_error_handlers
from lunz.fastapi.health import build_health_router, clear_probes, register_probe
from lunz.fastapi.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from lunz.fastapi.paging import MAX_PAGE_SIZE, PageParams, PageResult

__all__ = [
    "MAX_PAGE_SIZE",
    "REQUEST_ID_HEADER",
    "PageParams",
    "PageResult",
    "RequestContextMiddleware",
    "build_health_router",
    "clear_probes",
    "content_disposition",
    "download_response",
    "install_error_handlers",
    "register_probe",
]
