"""Реляционная модель. Время в секундах UTC, измерения в единицах шкалы."""

import time
from datetime import date

from sqlalchemy import CheckConstraint as Check
from sqlalchemy import ForeignKey as FK
from sqlalchemy import (
    Index,
    LargeBinary,
    text,
)
from sqlalchemy import UniqueConstraint as Unique
from sqlalchemy.orm import DeclarativeBase, Mapped
from sqlalchemy.orm import mapped_column as col


def now():
    return int(time.time())


class Base(DeclarativeBase):
    id: Mapped[int] = col(primary_key=True)
    created_at: Mapped[int] = col(default=now)


class User(Base):
    __tablename__ = "users"
    login: Mapped[str]
    login_norm: Mapped[str] = col(unique=True)
    password_hash: Mapped[str]
    role: Mapped[str] = col(default="user")
    revision: Mapped[int] = col(default=1, server_default="1")
    blocked: Mapped[bool] = col(default=False)
    __table_args__ = (Check("role IN ('admin','user')"),)


class Bootstrap(Base):
    __tablename__ = "bootstrap"
    invite_hash: Mapped[str]
    used_at: Mapped[int | None]
    __table_args__ = (Check("id=1"),)


class LoginSession(Base):
    __tablename__ = "sessions"
    user_id: Mapped[int] = col(FK("users.id"), index=True)
    token_hash: Mapped[str] = col(unique=True)
    csrf_hash: Mapped[str]
    expires_at: Mapped[int] = col(index=True)


class Meter(Base):
    __tablename__ = "meters"
    owner_id: Mapped[int] = col(FK("users.id"), index=True)
    kind: Mapped[str]
    serial: Mapped[str]
    location: Mapped[str]
    name: Mapped[str]
    integer_digits: Mapped[int]
    scale: Mapped[int]
    unit: Mapped[str]
    calibration: Mapped[str | None]
    mechanism: Mapped[str]
    installed_on: Mapped[date | None]
    status: Mapped[str] = col(default="active")
    revision: Mapped[int] = col(default=1)
    archived_at: Mapped[int | None]
    analyzed_policy_id: Mapped[int | None] = col(FK("anomaly_settings.id"))
    __table_args__ = (
        Check("integer_digits>0 AND scale>=0 AND integer_digits+scale<=15"),
        Check("(kind='water' AND unit='м³') OR (kind='electricity' AND unit='кВт·ч')"),
        Check(
            "(status IN ('active','inactive') AND archived_at IS NULL) OR (status='archived' AND archived_at IS NOT NULL)"
        ),
        Index(
            "uq_live_meter",
            "owner_id",
            "kind",
            "serial",
            unique=True,
            sqlite_where=text("archived_at IS NULL"),
        ),
    )

    @property
    def digits(self):
        return self.integer_digits + self.scale


class Reading(Base):
    __tablename__ = "readings"
    meter_id: Mapped[int] = col(FK("meters.id"))
    taken_at: Mapped[int]
    raw_text: Mapped[str | None]
    ocr_units: Mapped[int | None]
    value_units: Mapped[int | None]
    confidence_ppm: Mapped[int | None]
    corrected: Mapped[bool] = col(default=False)
    author_id: Mapped[int] = col(FK("users.id"))
    editor_id: Mapped[int] = col(FK("users.id"))
    status: Mapped[str] = col(default="queued")
    confirmed_at: Mapped[int | None]
    error_code: Mapped[str | None]
    ocr_details: Mapped[str | None]
    ocr_region: Mapped[str | None]
    __table_args__ = (
        Check("status IN ('queued','ready','failed','confirmed')"),
        Check(
            "(status='confirmed' AND value_units IS NOT NULL AND confirmed_at IS NOT NULL) OR (status!='confirmed' AND value_units IS NULL AND confirmed_at IS NULL)"
        ),
        Check(
            "value_units IS NULL OR (typeof(value_units)='integer' AND value_units BETWEEN 0 AND 999999999999999)"
        ),
        Check(
            "ocr_units IS NULL OR (typeof(ocr_units)='integer' AND ocr_units BETWEEN 0 AND 999999999999999)"
        ),
        Check("confidence_ppm BETWEEN 0 AND 1000000"),
        Index(
            "uq_confirmed_time",
            "meter_id",
            "taken_at",
            unique=True,
            sqlite_where=text("status='confirmed'"),
        ),
        Index("ix_reading_period", "status", "taken_at"),
        Index("ix_history", "meter_id", "status", "taken_at"),
    )


class ReadingImage(Base):
    __tablename__ = "reading_images"
    reading_id: Mapped[int] = col(FK("readings.id"), index=True)
    digest: Mapped[str]
    mime: Mapped[str]
    content: Mapped[bytes] = col(LargeBinary, deferred=True)
    __table_args__ = (Unique("reading_id", "digest"),)


class AnomalySettings(Base):
    __tablename__ = "anomaly_settings"
    author_id: Mapped[int | None] = col(FK("users.id"))
    kind: Mapped[str | None]
    growth_percent_bp: Mapped[int]
    min_seconds: Mapped[int]
    max_seconds: Mapped[int]
    __table_args__ = (
        Index("ix_policy_resource", "kind", "id"),
        Check("growth_percent_bp>=0 AND min_seconds>=0 AND max_seconds>=min_seconds"),
    )


class Anomaly(Base):
    __tablename__ = "anomalies"
    reading_id: Mapped[int] = col(FK("readings.id"), index=True)
    policy_id: Mapped[int] = col(FK("anomaly_settings.id"))
    kind: Mapped[str]
    message: Mapped[str]
    __table_args__ = (
        Index("ix_events_time", "created_at"),
        Unique("reading_id", "kind"),
        Check("kind IN ('growth','interval')"),
    )


class Notification(Base):
    __tablename__ = "notifications"
    user_id: Mapped[int] = col(FK("users.id"), index=True)
    reading_id: Mapped[int] = col(FK("readings.id"))
    message: Mapped[str]
    kind: Mapped[str | None]
    active: Mapped[bool] = col(server_default="1")
    __table_args__ = (Index("uq_notice", "reading_id", "kind", unique=True),)
    read_at: Mapped[int | None]


class AuditLog(Base):
    __tablename__ = "audit_log"
    actor_id: Mapped[int] = col(FK("users.id"), index=True)
    action: Mapped[str]
    target_id: Mapped[int]
    details: Mapped[str]
    __table_args__ = (Index("ix_audit_time", "created_at"),)


class BillingEvent(Base):
    __tablename__ = "billing_events"
    reading_id: Mapped[int] = col(FK("readings.id"), index=True)
    revision: Mapped[int]
    value_units: Mapped[int]
    payload: Mapped[str | None]
    last_error: Mapped[str | None]
    response: Mapped[str | None]
    delivered_at: Mapped[int | None]
    next_at: Mapped[int] = col(server_default="0")
    attempts: Mapped[int] = col(server_default="0")
    status: Mapped[str] = col(default="pending")
    __table_args__ = (
        Unique("reading_id", "revision"),
        Index("ix_due", "status", "next_at"),
        Check("status IN ('pending','sending','retry','sent','failed')"),
    )
