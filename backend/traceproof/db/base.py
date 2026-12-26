"""SQLAlchemy 基座：UTC 时间类型与声明式 Base（MS1 / G1-1）。"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import String, TypeDecorator


def utcnow() -> datetime:
    """当前 UTC 时间（秒 / 微秒精度，与契约 `UtcDatetime` 一致）。"""
    return datetime.now(UTC)


class UtcDateTime(TypeDecorator[datetime]):
    """UTC datetime ↔ ISO 8601 字符串（`2026-12-26T10:00:00Z`，与 Pydantic JSON 输出一致）。"""

    impl = String(32)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: object) -> str | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("UtcDateTime 只接受带时区的时间")
        return value.astimezone(UTC).isoformat().replace("+00:00", "Z")

    def process_result_value(self, value: str | None, dialect: object) -> datetime | None:
        if value is None:
            return None
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


class Base(DeclarativeBase):
    """所有 ORM 表的声明式基类。"""
