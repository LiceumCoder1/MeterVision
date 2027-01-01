"""Переходы состояний и точная арифметика. Классификацию выполняет только порт."""

import re, json, os, uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select

from app.api.common import fail, iso
from app.contracts.anomalies import Event, Point, Policy
from app.storage.models import (
    Anomaly,
    AnomalySettings,
    BillingEvent,
    Notification,
    Reading,
    now,
)


def number(units, scale):
    if units is not None:
        return format(Decimal(units).scaleb(-scale), f".{scale}f")


def units(value, scale, digits):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{1,15}(?:\.[0-9]{1,14})?", value
    ):
        fail(422, "invalid_number", "Ожидается десятичная строка", "value")
    whole, _, fraction = value.partition(".")
    if len(whole.lstrip("0")) > digits - scale or len(fraction) > scale:
        fail(422, "out_of_range", "Значение не соответствует шкале", "value")
    return int(whole + fraction.ljust(scale, "0"))


def record_ocr(db, reading_id, raw_text, candidate, confidence):
    """Только доверенный локальный обработчик. Вызов внутри транзакции записи."""
    from app.storage.models import Meter

    row = db.get(Reading, reading_id)
    if not row or row.status != "queued":
        fail(409, "already_processed", "Фото уже обработано")
    m = db.get(Meter, row.meter_id)
    if not raw_text or len(raw_text) > 150:
        fail(422, "invalid_ocr", "Проверьте результат OCR")
    ppm = units(confidence, 6, 7)
    if ppm > 1000000:
        fail(422, "invalid_confidence", "Недопустимая уверенность")
    row.ocr_units = units(candidate, m.scale, m.digits)
    row.raw_text = raw_text
    row.confidence_ppm = ppm
    row.status = "ready"
    db.flush()


def confirmed(m):
    return select(Reading).where(
        Reading.meter_id == m.id, Reading.status == "confirmed"
    )


def settings(db, kind=None):
    return db.scalar(
        select(AnomalySettings)
        .where((AnomalySettings.kind == kind) | AnomalySettings.kind.is_(None))
        .order_by(AnomalySettings.id.desc())
        .limit(1)
    )


def analyze_history(db, m, analyzer):
    notices = {
        (n.reading_id, n.kind): n
        for n in db.scalars(
            select(Notification).where(
                Notification.reading_id.in_(confirmed(m).with_only_columns(Reading.id))
            )
        )
    }
    for n in notices.values():
        n.active = False
    if analyzer is None:
        m.analyzed_policy_id = None
        return
    s = settings(db, m.kind)
    history = tuple(
        Point(
            r.id,
            datetime.fromtimestamp(r.taken_at, UTC),
            Decimal(r.value_units).scaleb(-m.scale),
        )
        for r in db.scalars(confirmed(m).order_by(Reading.taken_at))
    )
    policy = Policy(
        Decimal(s.growth_percent_bp).scaleb(-2), s.min_seconds, s.max_seconds
    )
    ids = {p.reading_id for p in history}
    seen = set()
    try:
        events = analyzer(history, policy)
        if not isinstance(events, tuple):
            raise ValueError
        for e in events:
            if (
                not isinstance(e, Event)
                or e.reading_id not in ids
                or e.kind not in ("growth", "interval")
                or not e.message.strip()
                or len(e.message) > 240
                or (e.reading_id, e.kind) in seen
            ):
                raise ValueError
            seen.add((e.reading_id, e.kind))
    except Exception:
        fail(503, "analysis_failed", "Анализ не завершён, запись отменена")
    stmt = Anomaly.reading_id.in_(confirmed(m).with_only_columns(Reading.id))
    # При пересчёте сохраняем ID и дату первого обнаружения действующих событий.
    old = {(a.reading_id, a.kind): a for a in db.scalars(select(Anomaly).where(stmt))}
    for e in events:
        notice = notices.get((e.reading_id, e.kind))
        if not notice:
            notice = Notification(
                user_id=m.owner_id, reading_id=e.reading_id, kind=e.kind
            )
            db.add(notice)
        notice.active = True
        notice.message = e.message
        current = old.pop((e.reading_id, e.kind), None)
        if current:
            current.policy_id = s.id
            current.message = e.message
            continue
        db.add(
            Anomaly(
                reading_id=e.reading_id, policy_id=s.id, kind=e.kind, message=e.message
            )
        )
    for obsolete in old.values():
        db.delete(obsolete)
    m.analyzed_policy_id = s.id


def confirm(db, m, r, actor, stamp, value, analyzer):
    others = confirmed(m).where(Reading.id != r.id)
    if db.scalar(others.where(Reading.taken_at == stamp)):
        fail(409, "duplicate_time", "Показание на эту дату уже есть", "taken_at")
    prev = db.scalar(
        others.where(Reading.taken_at < stamp)
        .order_by(Reading.taken_at.desc())
        .limit(1)
    )
    after = db.scalar(
        others.where(Reading.taken_at > stamp).order_by(Reading.taken_at).limit(1)
    )
    if (prev and prev.value_units > value) or (after and after.value_units < value):
        fail(
            422,
            "reading_decreased",
            "Проверьте показание и дату относительно соседних записей",
            "value",
        )
    r.value_units = value
    r.taken_at = stamp
    r.corrected = r.ocr_units != value
    r.editor_id = actor.id
    r.status = "confirmed"
    r.confirmed_at = now()
    m.revision += 1
    db.flush()
    analyze_history(db, m, analyzer)
    snapshot = dict(
        event_id=uuid.uuid4().hex,
        source=os.getenv("MV_BILLING_SOURCE", "MeterVision"),
        reading_id=str(r.id),
        revision=m.revision,
        meter_id=str(m.id),
        serial=m.serial,
        resource=m.kind,
        unit="m3" if m.kind == "water" else "kWh",
        value=number(value, m.scale),
        taken_at=iso(stamp),
    )
    db.add(
        BillingEvent(
            reading_id=r.id,
            revision=m.revision,
            value_units=value,
            payload=json.dumps(snapshot),
        )
    )
