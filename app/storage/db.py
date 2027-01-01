import os
from pathlib import Path

from fastapi import Request
from sqlalchemy import URL, create_engine, event
from sqlalchemy.orm import Session


def database(path=None):
    file = Path(path or os.getenv("MV_DB", "var/meter.sqlite3")).absolute()
    file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    engine = create_engine(
        URL.create("sqlite", database=str(file)),
        connect_args={"check_same_thread": False, "timeout": 3},
    )

    @event.listens_for(engine, "connect")
    def sqlite_setup(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.create_aggregate("exact_sum", 2, ExactSum)
        conn.create_function("fold", 1, lambda s: s.casefold() if s else "")

    return engine


def transaction(request: Request):
    with Session(request.app.state.engine, expire_on_commit=False) as db, db.begin():
        # Захват записи до проверки прав и revision, включая параллельные PATCH.
        db.connection().exec_driver_sql(
            "BEGIN" if request.method in ("GET", "HEAD") else "BEGIN IMMEDIATE"
        )
        yield db


class ExactSum:
    """Сумма шкал в единицах 10^-14 без переполнения SQLite INTEGER."""

    def __init__(self):
        self.total = 0
        self.scale = 0

    def step(self, value, scale):
        if value is not None:
            self.total += value * 10 ** (14 - scale)
            self.scale = max(scale, self.scale)

    def finalize(self):
        digits = str(self.total).zfill(15)
        return digits[:-14] + (("." + digits[-14:][: self.scale]) if self.scale else "")
