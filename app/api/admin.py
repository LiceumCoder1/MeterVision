import csv
from io import StringIO
from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field
from sqlalchemy import func, select

from app.api.auth import Actor, Admin, audit
from app.api.common import DB, ID, Amount, Input, Instant, Paging, fail, iso
from app.api.meters import Kind
from app.api.readings import period
from app.services.history import analyze_history, number, settings, units
from app.storage.models import (
    Anomaly,
    AnomalySettings,
    Meter,
    Notification,
    Reading,
    now,
)

router = APIRouter()


class Thresholds(Input):
    growth_percent: Amount
    min_seconds: int = Field(strict=True, ge=0, le=2147483647)
    max_seconds: int = Field(strict=True, ge=0, le=2147483647)


def describe(s):
    return dict(
        id=str(s.id),
        growth_percent=number(s.growth_percent_bp, 2),
        min_seconds=s.min_seconds,
        max_seconds=s.max_seconds,
    )


@router.get("/admin/policy")
def policy(actor: Admin, db: DB):
    return describe(settings(db))


@router.put("/admin/policy", status_code=202)
def configure(body: Thresholds, actor: Admin, db: DB, request: Request):
    if body.min_seconds > body.max_seconds:
        fail(422, "interval", "Неверные границы интервала")
    s = AnomalySettings(
        author_id=actor.id,
        growth_percent_bp=units(body.growth_percent, 2, 10),
        min_seconds=body.min_seconds,
        max_seconds=body.max_seconds,
    )
    db.add(s)
    db.flush()
    analyzer = request.app.state.analyzer
    for m in db.scalars(
        select(Meter).where(
            Meter.id.in_(select(Reading.meter_id).where(Reading.status == "confirmed"))
        )
    ):
        analyze_history(db, m, analyzer)
    audit(db, actor, "policy.create", s.id, **describe(s))
    return dict(**describe(s), status="complete" if analyzer else "pending")


@router.get("/admin/reports")
def reports(
    actor: Admin,
    db: DB,
    start: Instant | None = Query(None, alias="from"),
    to: Instant | None = None,
    owner_id: ID | None = None,
    kind: Kind | None = None,
    format: Literal["json", "csv"] = "json",
):
    query = period(
        select(
            Reading.id, Reading.meter_id, Reading.value_units, Reading.taken_at
        ).where(Reading.status == "confirmed"),
        start,
        to,
    )
    readings = query.subquery()
    # Монотонная история позволяет получить границы расхода без суммирования значений.
    totals = (
        select(
            readings.c.meter_id,
            func.count().label("n"),
            func.min(readings.c.value_units).label("first"),
            func.max(readings.c.value_units).label("last"),
        )
        .group_by(readings.c.meter_id)
        .subquery()
    )
    stmt = (
        select(Meter, totals.c.n, totals.c.first, totals.c.last)
        .join(totals, totals.c.meter_id == Meter.id)
        .order_by(Meter.id)
    )
    if owner_id:
        stmt = stmt.where(Meter.owner_id == owner_id)
    if kind:
        stmt = stmt.where(Meter.kind == kind)
    rows = []
    for m, n, first, last in db.execute(stmt):
        if not m.analyzed_policy_id:
            return Response(status_code=202, headers={"Retry-After": "30"})
        events = dict(
            db.execute(
                select(Anomaly.kind, func.count())
                .join(readings, readings.c.id == Anomaly.reading_id)
                .where(
                    readings.c.meter_id == m.id,
                    Anomaly.policy_id == m.analyzed_policy_id,
                )
                .group_by(Anomaly.kind)
            ).all()
        )
        rows.append(
            dict(
                meter_id=str(m.id),
                owner_id=str(m.owner_id),
                kind=m.kind,
                count=n,
                first=number(first, m.scale),
                last=number(last, m.scale),
                consumption=number(last - first, m.scale) if n > 1 else None,
                growth=events.get("growth", 0),
                interval=events.get("interval", 0),
            )
        )
    if format == "json":
        return dict(items=rows)
    stream = StringIO()
    writer = csv.DictWriter(
        stream,
        fieldnames=[
            "meter_id",
            "owner_id",
            "kind",
            "count",
            "first",
            "last",
            "consumption",
            "growth",
            "interval",
        ],
    )
    writer.writeheader()
    writer.writerows(rows)
    return Response(
        stream.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=summary.csv"},
    )


@router.get("/notifications")
def notifications(actor: Actor, db: DB, page: Paging):
    return page.apply(
        db,
        select(Notification)
        .where(Notification.user_id == actor.id)
        .order_by(Notification.id.desc()),
        lambda n: dict(
            id=str(n.id),
            reading_id=str(n.reading_id),
            meter_id=str(db.get(Reading, n.reading_id).meter_id),
            kind="anomaly",
            severity="warning",
            message=n.message,
            read_at=iso(n.read_at),
            created_at=iso(n.created_at),
        ),
    )


@router.patch("/notifications/{notification_id}", status_code=204)
def mark(notification_id: ID, actor: Actor, db: DB):
    n = db.get(Notification, notification_id)
    if not n or n.user_id != actor.id:
        fail(404, "not_found", "Уведомление не найдено")
    n.read_at = n.read_at or now()
