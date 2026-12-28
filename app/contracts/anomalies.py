"""Порт v1. Точка подключения generated.anomalies.analyze."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol


class AnalysisError(ValueError):
    """Нарушена хронология, формат значений или политика."""


@dataclass(frozen=True, slots=True)
class Point:
    reading_id: int
    taken_at: datetime
    value: Decimal


@dataclass(frozen=True, slots=True)
class Policy:
    growth_percent: Decimal
    min_seconds: int
    max_seconds: int


@dataclass(frozen=True, slots=True)
class Event:
    reading_id: int
    kind: Literal["growth", "interval"]
    message: str


class Analyzer(Protocol):
    def __call__(self, history: tuple[Point, ...], policy: Policy) -> tuple[Event, ...]:
        """Вернуть упорядоченные события или вызвать AnalysisError."""
        ...
