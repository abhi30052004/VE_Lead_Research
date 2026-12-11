from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, TypeDecorator
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PortableJSON(TypeDecorator[Any]):
    """Cross-dialect JSON type: PostgreSQL JSONB in prod, standard JSON in SQLite."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(JSONB())
        return dialect.type_descriptor(JSON())


JSONType = PortableJSON()


class Base(DeclarativeBase):
    type_annotation_map = {
        dict[str, Any]: PortableJSON(),
        list[Any]: PortableJSON(),
    }
