"""文件下载响应：中文文件名按 RFC 5987 编码。"""

from __future__ import annotations

from urllib.parse import quote

from fastapi.responses import Response


def content_disposition(filename: str, *, inline: bool = False) -> str:
    kind = "inline" if inline else "attachment"
    ascii_fallback = filename.encode("ascii", errors="replace").decode("ascii").replace('"', "_") or "file"
    return f"{kind}; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"


def download_response(content: bytes, filename: str, *, media_type: str = "application/octet-stream") -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": content_disposition(filename)},
    )
