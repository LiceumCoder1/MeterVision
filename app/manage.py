"""Локальные команды оператора. Никаких стандартных паролей."""

import argparse
import secrets
import sys

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import digest, hasher
from app.api.common import ID, Amount, Input
from app.services.history import confirm, record_ocr
from app.storage.db import database
from app.storage.models import Bootstrap, Meter, Reading, User, now


def issue_invite(db):
    if db.get(Bootstrap, 1) or db.scalar(select(User.id).where(User.role == "admin")):
        raise SystemExit("Приглашение уже выдано или администратор существует")
    token = secrets.token_urlsafe(32)
    db.add(Bootstrap(id=1, invite_hash=digest(token)))
    return token


def seed(db):
    password = secrets.token_urlsafe(20)
    user = User(login="demo", login_norm="demo", password_hash=hasher.hash(password))
    db.add(user)
    db.flush()
    for i, (name, kind, unit) in enumerate(
        [
            ("Кухня", "water", "м³"),
            ("Ванная", "water", "м³"),
            ("Щиток", "electricity", "кВт·ч"),
        ]
    ):
        meter = Meter(
            owner_id=user.id,
            name=name,
            kind=kind,
            serial=f"000{i + 1}",
            location=name,
            integer_digits=5,
            scale=2,
            unit=unit,
            mechanism="roller",
        )
        db.add(meter)
        db.flush()
        for day, value in enumerate((10000, 10200, 12000)):
            stamp = now() - (3 - day) * 86400
            r = Reading(
                meter_id=meter.id, author_id=user.id, editor_id=user.id, taken_at=stamp
            )
            db.add(r)
            db.flush()
            candidate = f"{value // 100:05}.00"
            record_ocr(db, r.id, candidate, candidate, "0.95")
            confirm(db, meter, r, user, stamp, value + int(day == 2), None)
    return password


class OCRResult(Input):
    reading_id: ID
    raw_text: str = Field(min_length=1, max_length=150)
    candidate: Amount
    confidence: Amount


def accept_result(db, data):
    result = OCRResult.model_validate_json(data)
    record_ocr(db, **result.model_dump())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["invite", "seed", "ocr-result"])
    args = parser.parse_args()
    with Session(database()) as db, db.begin():
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        if args.command == "seed" and db.scalar(
            select(User.id).where(User.login_norm == "demo")
        ):
            raise SystemExit("Демонстрационный пользователь уже существует")
        if args.command == "ocr-result":
            try:
                accept_result(db, sys.stdin.buffer.read(4097))
            except HTTPException as error:
                raise SystemExit(error.detail["message"]) from error
            except ValueError as error:
                raise SystemExit("Некорректный результат OCR") from error
        else:
            token = issue_invite(db) if args.command == "invite" else seed(db)
    if args.command != "ocr-result":
        print(token)
