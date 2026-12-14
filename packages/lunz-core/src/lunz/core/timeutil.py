"""时间工具：统一 UTC 存、Asia/Shanghai 算自然日 / 月窗口。"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")


def utcnow() -> datetime:
    return datetime.now(UTC)


def shanghai_now() -> datetime:
    return datetime.now(SHANGHAI)


def to_shanghai(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(SHANGHAI)


def shanghai_day_start(value: datetime | None = None) -> datetime:
    """value 所在北京自然日 00:00 对应的带时区时间。"""
    local = to_shanghai(value or utcnow())
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def shanghai_month_start(value: datetime | None = None) -> datetime:
    local = to_shanghai(value or utcnow())
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()
