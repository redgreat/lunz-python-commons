"""上传校验：大小 / 扩展名 / MIME 白名单策略。"""

from __future__ import annotations

from dataclasses import dataclass, field

from lunz.core.errors import PayloadTooLarge, ValidationFailed

# 常见办公类型的 MIME 映射（校验用，不完整也不追求完整）
EXTENSION_MIME: dict[str, tuple[str, ...]] = {
    ".pdf": ("application/pdf",),
    ".png": ("image/png",),
    ".jpg": ("image/jpeg",),
    ".jpeg": ("image/jpeg",),
    ".gif": ("image/gif",),
    ".webp": ("image/webp",),
    ".mp3": ("audio/mpeg",),
    ".wav": ("audio/wav", "audio/x-wav"),
    ".m4a": ("audio/mp4", "audio/x-m4a"),
    ".mp4": ("video/mp4",),
    ".txt": ("text/plain",),
    ".md": ("text/markdown", "text/plain"),
    ".csv": ("text/csv", "application/vnd.ms-excel"),
    ".docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document",),
    ".xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",),
    ".pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation",),
    ".zip": ("application/zip", "application/x-zip-compressed"),
}


@dataclass
class UploadPolicy:
    """上传策略：大小上限 + 扩展名白名单 + 可选 MIME 校验。"""

    max_bytes: int = 20 * 1024 * 1024
    allowed_extensions: frozenset[str] = frozenset(EXTENSION_MIME)
    check_mime: bool = True
    # 已知类型的魔数校验（防改扩展名绕过）：仅覆盖高风险项
    check_magic: bool = True
    extra_extensions: frozenset[str] = field(default_factory=frozenset)


MAGIC_SIGNATURES: dict[str, bytes] = {
    ".pdf": b"%PDF",
    ".png": b"\x89PNG",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".gif": b"GIF8",
    ".zip": b"PK\x03\x04",
}


def file_extension(filename: str) -> str:
    dot = filename.rfind(".")
    if dot < 0:
        return ""
    return filename[dot:].lower()


def validate_upload(
    *,
    filename: str,
    data: bytes,
    content_type: str = "",
    policy: UploadPolicy | None = None,
) -> str:
    """校验上传内容。返回规范扩展名；不合法抛 ValidationFailed/PayloadTooLarge。"""
    policy = policy or UploadPolicy()
    ext = file_extension(filename)
    if not ext:
        raise ValidationFailed(fields={"filename": "缺少扩展名"})
    allowed = set(policy.allowed_extensions) | set(policy.extra_extensions)
    if ext not in allowed:
        raise ValidationFailed(fields={"filename": f"不允许的文件类型 {ext}"})
    if len(data) == 0:
        raise ValidationFailed(fields={"file": "空文件"})
    if len(data) > policy.max_bytes:
        raise PayloadTooLarge(f"文件超过大小上限 {policy.max_bytes // 1024 // 1024}MB")

    if policy.check_mime and content_type:
        expected = EXTENSION_MIME.get(ext)
        if expected and content_type not in expected:
            # MIME 与扩展名不符只告警级别场景多，但默认严格：拒绝
            raise ValidationFailed(fields={"content_type": f"{ext} 文件的 Content-Type 应为 {expected[0]}"})

    if policy.check_magic and ext in MAGIC_SIGNATURES:
        magic = MAGIC_SIGNATURES[ext]
        if not data.startswith(magic):
            raise ValidationFailed(fields={"file": f"文件内容与扩展名 {ext} 不符"})
    return ext
