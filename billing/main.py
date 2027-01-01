"""Демонстрационный получатель. Собственная БД, без импортов MeterVision."""

import os
import secrets
from datetime import datetime, UTC
from decimal import Decimal, localcontext, ROUND_HALF_UP
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from jinja2 import Environment, FileSystemLoader
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator
from sqlalchemy import create_engine, URL, text


class Measurement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,80}$")
    source: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,64}$")
    reading_id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    revision: int = Field(strict=True, ge=1, le=2**63 - 1)
    meter_id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    serial: str = Field(min_length=1, max_length=150, pattern=r"^[^\x00-\x1f]+$")
    resource: Literal["water", "electricity"]
    unit: Literal["m3", "kWh"]
    value: str = Field(pattern=r"^[0-9]{1,15}(\.[0-9]{1,14})?$")
    taken_at: AwareDatetime
    sent_at: AwareDatetime

    @model_validator(mode="after")
    def check(self):
        if (
            (self.resource == "water") != (self.unit == "m3")
            or len(self.value.replace(".", "")) > 15
            or not self.serial.strip()
        ):
            raise ValueError("Несовместимые данные")
        return self


def utc(dt):
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def create_app(path=None, secret=None):
    app = FastAPI(title="MeterBilling", docs_url=None, redoc_url=None)
    token = secret or os.getenv("MB_SECRET", "")
    file = Path(path or os.getenv("MB_DB", "var/demo-billing.sqlite3"))
    file.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(file.absolute())))
    app.state.engine = engine
    with engine.begin() as db:
        db.exec_driver_sql("""CREATE TABLE IF NOT EXISTS events(
        event_id TEXT PRIMARY KEY, source TEXT, reading_id TEXT, revision INTEGER, meter_id TEXT, serial TEXT,
        resource TEXT, unit TEXT, value TEXT, taken_at TEXT, sent_at TEXT, received_at TEXT,
        UNIQUE(source,reading_id,revision))""")
        db.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS meter ON events(source,meter_id)"
        )
    prices = {
        k: Decimal(os.getenv("MB_" + k.upper() + "_RATE", v))
        for k, v in [("water", "45.00"), ("electricity", "6.50")]
    }
    if any(
        not v.is_finite() or not 0 <= v <= 100000 or v.as_tuple().exponent < -4
        for v in prices.values()
    ):
        raise ValueError("Проверьте демонстрационные тарифы")

    @app.exception_handler(RequestValidationError)
    def invalid(req, exc):
        return JSONResponse(
            {
                "detail": "Проверьте идентификаторы, ресурс, единицу, значение и даты с часовым поясом"
            },
            422,
        )

    def verify(authorization: str = Header("")):
        if len(token) < 32:
            raise HTTPException(503, "Секрет не настроен")
        if not secrets.compare_digest(
            authorization.encode(), ("Bearer " + token).encode()
        ):
            raise HTTPException(401, "Неверный ключ")

    @app.get("/health")
    def health():
        with engine.connect() as db:
            db.execute(text("SELECT 1 FROM events LIMIT 1"))
        return {"status": "ok"}

    @app.post("/api/v1/readings", dependencies=[Depends(verify)])
    def receive(item: Measurement):
        data = item.model_dump()
        for key in ["taken_at", "sent_at"]:
            data[key] = utc(data[key])
        with engine.begin() as db:
            db.exec_driver_sql("BEGIN IMMEDIATE")
            old = (
                db.execute(
                    text("""SELECT * FROM events WHERE event_id=:event_id OR
                (source=:source AND reading_id=:reading_id AND revision=:revision)"""),
                    data,
                )
                .mappings()
                .first()
            )
            if old:
                if any(old[k] != v for k, v in data.items()):
                    raise HTTPException(409, "Конфликт события или версии")
                return dict(event_id=item.event_id, status="duplicate")
            if db.scalar(
                text("""SELECT 1 FROM events WHERE source=:source AND
             ((reading_id=:reading_id AND meter_id!=:meter_id) OR
              (meter_id=:meter_id AND resource!=:resource)) LIMIT 1"""),
                data,
            ):
                raise HTTPException(409, "Нарушена связь прибора и измерения")
            data["received_at"] = utc(datetime.now(UTC))
            db.execute(
                text("""INSERT INTO events VALUES(:event_id,:source,:reading_id,:revision,:meter_id,
               :serial,:resource,:unit,:value,:taken_at,:sent_at,:received_at)"""),
                data,
            )
        return dict(event_id=item.event_id, status="accepted")

    def viewer(
        credentials: HTTPBasicCredentials | None = Depends(HTTPBasic(auto_error=False)),
    ):
        password = os.getenv("MB_VIEW_PASSWORD", "")
        if (
            not password
            or not credentials
            or credentials.username != "demo"
            or not secrets.compare_digest(
                credentials.password.encode(), password.encode()
            )
        ):
            raise HTTPException(
                401,
                "Требуется доступ к демонстрации",
                headers={"WWW-Authenticate": "Basic"},
            )

    @app.get("/api/v1/summary", dependencies=[Depends(viewer)])
    def summary():
        with engine.connect() as db:
            db.exec_driver_sql("BEGIN")
            rows = db.execute(
                text("""WITH ranked AS (
            SELECT *,row_number() OVER(PARTITION BY source,reading_id ORDER BY revision DESC) n FROM events
            ), pairs AS (
            SELECT *, lag(value) OVER w previous, lag(taken_at) OVER w previous_time,
            count(*) OVER(PARTITION BY source,meter_id) measurements FROM ranked WHERE n=1
            WINDOW w AS (PARTITION BY source,meter_id ORDER BY taken_at,reading_id))
            SELECT *,row_number() OVER(PARTITION BY source,meter_id ORDER BY taken_at DESC,reading_id DESC) pos FROM pairs""")
            ).mappings()
            meters = []
            for row in rows:
                if row.pos != 1:
                    continue
                rate = prices[row.resource]
                delta = None
                charge = None
                if row.previous is not None and row.previous_time != row.taken_at:
                    with localcontext() as ctx:
                        ctx.prec = 50
                        diff = Decimal(row.value) - Decimal(row.previous)
                        if diff >= 0:
                            delta = format(diff, "f")
                            charge = str(
                                (diff * rate).quantize(
                                    Decimal("0.01"), rounding=ROUND_HALF_UP
                                )
                            )
                meters.append(
                    dict(**row, consumption=delta, charge=charge, rate=str(rate))
                )
            recent = [
                dict(row)
                for row in db.execute(
                    text("SELECT * FROM events ORDER BY rowid DESC LIMIT 50")
                ).mappings()
            ]
            return dict(
                meters=meters,
                measurements=sum(m["measurements"] for m in meters),
                events=db.scalar(text("SELECT count(*) FROM events")),
                recent=recent,
            )

    template = Environment(
        loader=FileSystemLoader(Path(__file__).parent), autoescape=True
    ).get_template("index.html")

    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(viewer)])
    def index():
        return HTMLResponse(
            template.render(**summary()), headers={"Cache-Control": "no-store"}
        )

    return app


app = create_app()
