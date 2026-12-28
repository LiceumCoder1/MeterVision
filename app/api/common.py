import re
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy.orm import Session

from app.storage.db import transaction

DB = Annotated[Session, Depends(transaction, scope="function")]


def validate_id(value):
    if type(value) is int or (
        isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and len(value) <= 19
    ):
        return value
    raise ValueError("Целочисленный идентификатор")


ID = Annotated[int, Field(gt=0, le=9223372036854775807), BeforeValidator(validate_id)]
ISO_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$"
Instant = Annotated[str, Field(pattern=ISO_PATTERN)]
Amount = Annotated[str, Field(pattern=r"^[0-9]{1,15}(\.[0-9]{1,14})?$")]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


def fail(status, code, message, field=None):
    raise HTTPException(status, dict(code=code, message=message, field=field))


def iso(value):
    return datetime.fromtimestamp(value, UTC).isoformat() if value is not None else None


def timestamp(value):
    try:
        if not re.fullmatch(ISO_PATTERN, value):
            raise ValueError
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None or dt.microsecond or not 1900 <= dt.year <= 9998:
            raise ValueError
        return int(dt.timestamp())
    except (ValueError, OverflowError):
        fail(
            422,
            "invalid_time",
            "Нужны дата, время с точностью до секунды и часовой пояс",
            "taken_at",
        )


class Page:
    def __init__(
        self,
        limit: int = Query(25, ge=1, le=100),
        cursor: int = Query(0, ge=0, le=10**9),
    ):
        self.limit = limit
        self.cursor = cursor

    def apply(self, db, query, render):
        rows = db.scalars(query.offset(self.cursor).limit(self.limit + 1)).all()
        return dict(
            items=[render(row) for row in rows[: self.limit]],
            next_cursor=str(self.cursor + self.limit)
            if len(rows) > self.limit
            else None,
        )


Paging = Annotated[Page, Depends()]


def order(query, column, direction, pk):
    return query.order_by(
        *[c.desc() if direction == "desc" else c.asc() for c in (column, pk)]
    )
