"""Порт v1. Точка подключения generated.export.write_history."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import BinaryIO, Iterable, Literal, Protocol


class ExportError(Exception):
    """Некорректный формат или невозможность завершить запись."""


@dataclass(frozen=True, slots=True)
class MeterMeta:
    serial: str
    kind: Literal["water", "electricity"]
    unit: str
    digits: int
    scale: int


@dataclass(frozen=True, slots=True)
class HistoryRow:
    taken_at: datetime
    raw_text: str
    value: Decimal
    corrected: bool
    consumption: Decimal | None


class HistoryWriter(Protocol):
    def __call__(self, meta: MeterMeta, rows: Iterable[HistoryRow],
                 format: Literal["csv", "xlsx"], target: BinaryIO) -> None:
        """Записать в пустой поток вызывающей стороны или вызвать ExportError."""
        ...
