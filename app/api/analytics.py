"""Административные выборки. Все переменные SQL-фрагменты выбираются из констант."""

import csv
from tempfile import SpooledTemporaryFile
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from starlette.background import BackgroundTask

from app.api.auth import Admin
from app.api.common import DB, ID, Instant, Paging, fail, iso, timestamp
from app.api.meters import Kind
from app.services.history import number

router = APIRouter(prefix="/admin")


def scope(
    start: Instant | None = Query(None, alias="from"),
    to: Instant | None = None,
    owner_id: ID | None = None,
    meter_id: ID | None = None,
    kind: Kind | None = None,
    mechanism: Literal["roller", "dial", "analog", "mixed"] | None = None,
):
    lo = timestamp(start) if start else -2208988800
    hi = timestamp(to) if to else 253370764800
    if lo >= hi:
        fail(422, "range", "Проверьте границы периода")
    return dict(
        lo=lo, hi=hi, owner=owner_id, meter=meter_id, kind=kind, mechanism=mechanism
    )


Scope = Annotated[dict, Depends(scope)]

METERS = """selected AS (
  SELECT m.*,u.login FROM meters m JOIN users u ON m.owner_id=u.id
  WHERE (:owner IS NULL OR m.owner_id=:owner) AND (:meter IS NULL OR m.id=:meter)
    AND (:kind IS NULL OR m.kind=:kind) AND (:mechanism IS NULL OR m.mechanism=:mechanism)
)"""

# Окно вычисляется до фильтрации по времени, признаку правки и пагинации.
BASE = (
    "WITH "
    + METERS
    + """, samples AS (
 SELECT r.id,r.meter_id,r.taken_at,r.value_units,r.status,r.error_code,r.ocr_units,r.corrected,
 r.value_units-lag(r.value_units) OVER (
   PARTITION BY r.meter_id,r.status ORDER BY r.taken_at,r.id) AS delta
 FROM readings r JOIN selected m ON m.id=r.meter_id WHERE r.taken_at<:hi
), data AS (
 SELECT s.*,g.id AS growth,i.id AS interval
 FROM samples s JOIN selected m ON m.id=s.meter_id
 LEFT JOIN anomalies g ON g.reading_id=s.id AND g.policy_id=m.analyzed_policy_id AND g.kind='growth'
 LEFT JOIN anomalies i ON i.reading_id=s.id AND i.policy_id=m.analyzed_policy_id AND i.kind='interval'
 WHERE s.taken_at>=:lo
)
"""
)
METRICS = """
 count(distinct CASE WHEN m.status='active' THEN m.id END) active,
 count(distinct CASE WHEN m.status='active' AND m.kind='water' THEN m.id END) water_meters,
 count(distinct CASE WHEN m.status='active' AND m.kind='electricity' THEN m.id END) electricity_meters,
 count(*) filter(where d.status='confirmed') confirmed,
 count(*) filter(where d.status='queued') queued,
 count(*) filter(where d.status='ready') ready,
 count(*) filter(where d.status='failed') failed,
 count(*) filter(where d.status='confirmed' AND d.corrected) corrected,
 count(*) filter(where d.status='confirmed' AND d.ocr_units IS NULL) manual,
 count(*) filter(where d.error_code IS NOT NULL) failures,
 count(*) filter(where d.error_code IS NOT NULL OR d.ocr_units IS NOT NULL) attempts,
 count(*) filter(where d.status='confirmed' AND m.analyzed_policy_id IS NULL) pending,
 count(d.growth) growth,count(d.interval) interval,
 exact_sum(d.delta,m.scale) filter(where m.kind='water' AND d.delta IS NOT NULL) water,
 exact_sum(d.delta,m.scale) filter(where m.kind='electricity' AND d.delta IS NOT NULL) electricity
"""
TOTAL = (
    BASE + "SELECT " + METRICS + " FROM selected m LEFT JOIN data d ON d.meter_id=m.id"
)
DAY = "strftime(CASE WHEN :hi-:lo>34560000 THEN '%Y-%m' ELSE '%Y-%m-%d' END,{},'unixepoch')"


def summary(row, available):
    result = dict(row)
    if not available or result["pending"]:
        result["growth"] = result["interval"] = None
    result["anomalies"] = (
        None if result["growth"] is None else result["growth"] + result["interval"]
    )
    result["ocr_edits"] = result["corrected"] - result["manual"]
    return result


@router.get("/overview")
def overview(actor: Admin, db: DB, filters: Scope, request: Request):
    available = request.app.state.analyzer is not None
    totals = summary(db.execute(text(TOTAL), filters).mappings().one(), available)
    totals.update(
        db.execute(
            text("""SELECT count(*) users,count(*) filter(where blocked) blocked,
        (SELECT count(*) FROM reading_images p JOIN readings r ON r.id=p.reading_id WHERE r.status='queued') photos
        FROM users""")
        )
        .mappings()
        .one()
    )
    sql = (
        BASE
        + "SELECT "
        + DAY.format("d.taken_at")
        + " day,"
        + METRICS
        + """
      FROM selected m JOIN data d ON d.meter_id=m.id GROUP BY day ORDER BY day"""
    )
    series = [summary(r, available) for r in db.execute(text(sql), filters).mappings()]
    return dict(totals=totals, series=series, available=available)


def paged(db, sql, params, page, render):
    result = (
        db.execute(
            text(sql + " LIMIT :size OFFSET :skip"),
            dict(params, size=page.limit + 1, skip=page.cursor),
        )
        .mappings()
        .all()
    )
    return dict(
        items=[render(r) for r in result[: page.limit]],
        next_cursor=str(page.cursor + page.limit) if len(result) > page.limit else None,
    )


SEARCH = """ AND (:q='' OR instr(fold(m.login),:q) OR instr(fold(m.name),:q)
  OR instr(fold(m.location),:q) OR instr(fold(m.serial),:q) OR instr(fold(coalesce(r.raw_text,'')),:q))"""
IDENTITY = """m.name,m.serial,m.location,m.kind,m.unit,m.login,cast(m.owner_id AS text) owner_id,
 cast(m.id AS text) meter_id,m.scale,r.taken_at,r.value_units"""


def record(row):
    data = dict(row)
    data["taken_at"] = iso(data["taken_at"])
    data["value"] = number(data.pop("value_units"), data["scale"])
    return data


@router.get("/readings")
def readings(
    actor: Admin,
    db: DB,
    filters: Scope,
    page: Paging,
    q: str = Query("", max_length=150),
    corrected: bool | None = None,
    has_event: bool | None = None,
    sort: Literal["taken_at", "login", "serial", "uploaded_at"] = "taken_at",
    direction: Literal["asc", "desc"] = "desc",
):
    key = {
        "taken_at": "r.taken_at",
        "login": "m.login",
        "serial": "m.serial",
        "uploaded_at": "r.created_at",
    }[sort]
    sql = (
        BASE
        + "SELECT "
        + IDENTITY
        + """,cast(r.id AS text) id,r.raw_text,r.ocr_units,r.corrected,
      r.created_at,r.confirmed_at,r.error_code,d.delta,m.analyzed_policy_id IS NULL pending,
      g.message growth,i.message interval
      FROM data d JOIN selected m ON d.meter_id=m.id JOIN readings r ON r.id=d.id
      LEFT JOIN anomalies g ON g.id=d.growth LEFT JOIN anomalies i ON i.id=d.interval
      WHERE d.status='confirmed' AND (:corrected IS NULL OR r.corrected=:corrected)
      AND (:event IS NULL OR (m.analyzed_policy_id IS NOT NULL AND
       (d.growth IS NOT NULL OR d.interval IS NOT NULL)=:event))"""
        + SEARCH
        + f" ORDER BY {key} {direction}, r.id {direction}"
    )

    def render(row):
        data = record(row)
        data.update(
            candidate=number(data.pop("ocr_units"), row.scale),
            consumption=number(data.pop("delta"), row.scale),
            uploaded_at=iso(data.pop("created_at")),
            confirmed_at=iso(row.confirmed_at),
        )
        return data

    return paged(
        db,
        sql,
        dict(filters, q=q.casefold(), corrected=corrected, event=has_event),
        page,
        render,
    )


@router.get("/anomalies")
def anomalies(
    actor: Admin,
    db: DB,
    filters: Scope,
    page: Paging,
    request: Request,
    q: str = Query("", max_length=150),
    event: Literal["growth", "interval"] | None = None,
    sort: Literal["created_at", "login", "kind"] = "created_at",
    direction: Literal["asc", "desc"] = "desc",
):
    params = dict(filters, event=event, q=q.casefold())
    base = "WITH " + METERS + " "
    pending = db.scalar(
        text(
            base
            + """SELECT count(*) FROM readings r JOIN selected m ON m.id=r.meter_id
        WHERE m.analyzed_policy_id IS NULL AND r.status='confirmed'
        AND r.taken_at>=:lo AND r.taken_at<:hi"""
            + SEARCH
        ),
        params,
    )
    if request.app.state.analyzer is None:
        return dict(available=False, pending=pending, items=[], next_cursor=None)
    source = (
        """ FROM anomalies a JOIN readings r ON r.id=a.reading_id
        JOIN selected m ON m.id=r.meter_id AND m.analyzed_policy_id=a.policy_id
        JOIN anomaly_settings s ON s.id=a.policy_id
        WHERE a.created_at>=:lo AND a.created_at<:hi AND (:event IS NULL OR a.kind=:event)
    """
        + SEARCH
    )
    counts = (
        db.execute(
            text(
                base
                + """SELECT count(distinct m.id) meters,
      count(*) filter(where a.kind='growth') growth,count(*) filter(where a.kind='interval') interval"""
                + source
            ),
            params,
        )
        .mappings()
        .one()
    )
    series = (
        db.execute(
            text(
                base
                + "SELECT "
                + DAY.format("a.created_at")
                + " day,count(*) n"
                + source
                + " GROUP BY day ORDER BY day"
            ),
            params,
        )
        .mappings()
        .all()
    )
    key = {"created_at": "a.created_at", "login": "m.login", "kind": "a.kind"}[sort]
    sql = (
        base
        + "SELECT "
        + IDENTITY
        + """,cast(a.id AS text) id,cast(r.id AS text) reading_id,
        a.created_at,a.kind event,a.message,cast(s.id AS text) version,s.growth_percent_bp,s.min_seconds,s.max_seconds
    """
        + source
        + f" ORDER BY {key} {direction},a.id {direction}"
    )

    def render(row):
        data = record(row)
        data.update(
            created_at=iso(row.created_at),
            growth_percent=number(data.pop("growth_percent_bp"), 2),
        )
        return data

    return dict(
        **paged(db, sql, params, page, render),
        available=True,
        pending=pending,
        series=series,
        **counts,
    )


GROUPS = {
    "meter": ("cast(m.id AS text) id,m.login,m.name,m.serial,m.kind", "m.id"),
    "user": ("cast(m.owner_id AS text) id,m.login", "m.owner_id"),
}


def report(db, params, page, group, fmt, available):
    total = summary(db.execute(text(TOTAL), params).mappings().one(), available)

    def query(by):
        fields, key = GROUPS[by]
        return (
            BASE
            + "SELECT "
            + fields
            + ","
            + METRICS
            + " FROM selected m LEFT JOIN data d ON d.meter_id=m.id GROUP BY "
            + key
            + " ORDER BY "
            + key
        )

    if fmt == "json":
        return dict(
            totals=total,
            available=available,
            **paged(db, query(group), params, page, lambda r: summary(r, available)),
        )
    # Только агрегаты. Выгрузка формируется в рамках снимка БД и затем отдаётся порциями.
    file = SpooledTemporaryFile(
        mode="w+", encoding="utf-8", newline="", max_size=1000000
    )
    file.write("\ufeff")
    writer = csv.writer(file, delimiter=";")
    fields = [
        "active",
        "confirmed",
        "water",
        "electricity",
        "anomalies",
        "growth",
        "interval",
        "pending",
        "corrected",
        "manual",
        "failures",
        "attempts",
    ]
    writer.writerow(
        [
            "Уровень",
            "ID",
            "Пользователь",
            "Прибор",
            "Номер",
            "Активные приборы",
            "Замеры",
            "Вода, м³",
            "Электроэнергия, кВт·ч",
            "Аномалии",
            "Рост",
            "Интервал",
            "Ожидают анализа",
            "Ручной ввод и правки",
            "Без OCR",
            "Отказы OCR",
            "Завершённые попытки OCR",
        ]
    )

    def safe(s):
        return "'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s

    def write(level, r):
        writer.writerow(
            [
                level,
                r.get("id", ""),
                *[safe(r.get(k, "")) for k in ("login", "name", "serial")],
                *[r[k] for k in fields],
            ]
        )

    write("Итого", total)
    for by, title in (("user", "Пользователь"), ("meter", "Прибор")):
        for row in db.execute(text(query(by)), params).mappings():
            write(title, summary(row, available))
    file.seek(0)
    return StreamingResponse(
        iter(lambda: file.read(32768), ""),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=summary.csv"},
        background=BackgroundTask(file.close),
    )
