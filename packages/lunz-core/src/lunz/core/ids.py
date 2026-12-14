"""ID 工具：UUIDv7（时间有序，用于 request_id 与日志表外部关联）。"""

from __future__ import annotations

import uuid as stdlib_uuid

import uuid_utils.compat as uuid_utils


def new_uuid7() -> str:
    return str(uuid_utils.uuid7())


def new_uuid7_compact() -> str:
    return uuid_utils.uuid7().hex


def is_uuid7(value: str) -> bool:
    try:
        parsed = stdlib_uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return parsed.version == 7
