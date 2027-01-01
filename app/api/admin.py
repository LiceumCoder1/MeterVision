import csv
from io import StringIO
from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field
from sqlalchemy import func, select, update

from app.api import analytics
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
router.include_router(analytics.router)


class Thresholds(Input):
    kind: Kind | None = None
    revision: ID | None = None
    growth_percent: Amount
    min_seconds: int = Field(strict=True, ge=0, le=2147483647)
    max_seconds: int = Field(strict=True, ge=0, le=2147483647)


def describe(s):
    return dict(
        id=str(s.id),
        kind=s.kind,
        growth_percent=number(s.growth_percent_bp, 2),
        min_seconds=s.min_seconds,
        max_seconds=s.max_seconds,
    )


@router.get("/admin/policy")
def policy(actor: Admin, db: DB, request: Request, kind: Kind | None = None):
    query = (
        select(func.count(Reading.id))
        .join(Meter)
        .where(Reading.status == "confirmed", Meter.analyzed_policy_id.is_(None))
    )
    if kind:
        query = query.where(Meter.kind == kind)
    pending = db.scalar(query)
    return dict(
        **describe(settings(db, kind)),
        pending=pending,
        status="pending" if pending or not request.app.state.analyzer else "complete",
    )


@router.put("/admin/policy", status_code=202)
def configure(body: Thresholds, actor: Admin, db: DB, request: Request):
    if body.min_seconds > body.max_seconds:
        fail(422, "interval", "Неверные границы интервала")
    prior = settings(db, body.kind)
    if body.revision is not None and prior.id != body.revision:
        fail(409, "conflict", "Настройки уже изменены. Загрузите актуальную версию")
    s = AnomalySettings(
        kind=body.kind,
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
            Meter.kind == body.kind if body.kind else True,
            Meter.id.in_(select(Reading.meter_id).where(Reading.status == "confirmed")),
        )
    ):
        analyze_history(db, m, analyzer)
    audit(
        db,
        actor,
        "policy.create",
        s.id,
        before=describe(prior),
        after=describe(s),
        **describe(s),
    )
    return dict(**describe(s), status="complete" if analyzer else "pending")


@router.get("/admin/reports")
def reports(
    request: Request,
    page: Paging,
    filters: analytics.Scope,
    actor: Admin,
    db: DB,
    view: Literal["classic", "summary"] = "classic",
    group: Literal["meter", "user"] = "meter",
    start: Instant | None = Query(None, alias="from"),
    to: Instant | None = None,
    owner_id: ID | None = None,
    kind: Kind | None = None,
    format: Literal["json", "csv"] = "json",
):
    if view == "summary":
        return analytics.report(
            db, filters, page, group, format, request.app.state.analyzer is not None
        )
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
    events_by_meter = {}
    for mid, event, n_events in db.execute(
        select(readings.c.meter_id, Anomaly.kind, func.count())
        .join(Anomaly, Anomaly.reading_id == readings.c.id)
        .join(Meter, Meter.id == readings.c.meter_id)
        .where(Anomaly.policy_id == Meter.analyzed_policy_id)
        .group_by(readings.c.meter_id, Anomaly.kind)
    ):
        events_by_meter.setdefault(mid, {})[event] = n_events
    rows = []
    for m, n, first, last in db.execute(stmt):
        if not m.analyzed_policy_id:
            return Response(status_code=202, headers={"Retry-After": "30"})
        events = events_by_meter.get(m.id, {})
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
def notifications(
    actor: Actor,
    db: DB,
    page: Paging,
    request: Request,
    read: bool | None = None,
    active: bool | None = None,
):
    q = (
        select(Notification, Reading.meter_id)
        .join(Reading)
        .where(Notification.user_id == actor.id)
    )
    if read is not None:
        q = q.where(
            Notification.read_at.is_not(None)
            if read
            else Notification.read_at.is_(None)
        )
    if active is not None:
        q = q.where(Notification.active == active)
    rows = db.execute(
        q.order_by(Notification.id.desc()).offset(page.cursor).limit(page.limit + 1)
    ).all()
    return dict(
        available=request.app.state.analyzer is not None,
        items=[
            dict(
                id=str(n.id),
                reading_id=str(n.reading_id),
                meter_id=str(mid),
                kind=n.kind or "anomaly",
                severity="warning",
                active=n.active,
                message=n.message,
                read_at=iso(n.read_at),
                created_at=iso(n.created_at),
            )
            for n, mid in rows[: page.limit]
        ],
        next_cursor=str(page.cursor + page.limit) if len(rows) > page.limit else None,
    )


@router.patch("/notifications/read-all", status_code=204)
def read_all(actor: Actor, db: DB):
    db.execute(
        update(Notification)
        .where(Notification.user_id == actor.id, Notification.read_at.is_(None))
        .values(read_at=now())
    )


@router.patch("/notifications/{notification_id}", status_code=204)
def mark(notification_id: ID, actor: Actor, db: DB):
    n = db.get(Notification, notification_id)
    if not n or n.user_id != actor.id:
        fail(404, "not_found", "Уведомление не найдено")
    n.read_at = n.read_at or now()
