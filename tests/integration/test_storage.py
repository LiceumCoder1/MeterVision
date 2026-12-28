import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.manage import accept_result, seed
from app.storage.db import database
from app.storage.models import Reading


def test_migration_cycle_and_seed(tmp_path):
    path = tmp_path / "database.sqlite"
    cfg = Config("alembic.ini")
    cfg.attributes["db"] = path
    command.upgrade(cfg, "head")
    command.check(cfg)
    engine = database(path)
    with Session(engine) as db, db.begin():
        assert seed(db)
        assert len(db.scalars(select(Reading)).all()) == 9
        assert db.execute(text("pragma foreign_key_check")).all() == []
        assert db.scalar(text("pragma foreign_keys")) == 1
    engine.dispose()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_boundary_value_and_date(client, server):
    meter = client.post(
        "/api/v1/meters",
        json=dict(
            serial="001",
            location="А",
            kind="electricity",
            integer_digits=1,
            scale=14,
            installed_on="2025-01-01",
            mechanism="dial",
            name="Свет",
        ),
    ).json()
    assert meter["unit"] == "кВт·ч" and meter["digits"] == 15
    url = f"/api/v1/meters/{meter['id']}/readings"
    payload = dict(
        value="9.99999999999999", revision=1, taken_at="2026-04-01T10:00:00Z"
    )
    assert client.post(url, json={**payload, "revision": True}).status_code == 422
    assert client.post(url, json={**payload, "raw_text": "подмена"}).status_code == 422
    assert client.post(url, json=payload).json()["value"] == payload["value"]
    assert (
        client.post(
            url,
            json={**payload, "revision": 2, "taken_at": "2026-04-01T13:00:00+03:00"},
        ).status_code
        == 409
    )
    with Session(server.state.engine) as db:
        assert db.scalar(text("SELECT typeof(value_units) FROM readings")) == "integer"
        assert db.scalar(select(Reading.value_units)) == 999999999999999


def test_expiration_and_bootstrap(client, server):
    with Session(server.state.engine) as db, db.begin():
        db.execute(text("update sessions set expires_at=1"))
    assert client.get("/api/v1/sessions/current").status_code == 401
    assert client.get("/api/v1/health/ready").status_code == 503


def test_trusted_ocr_input(server, client, meter):
    with Session(server.state.engine) as db, db.begin():
        row = Reading(meter_id=1, author_id=1, editor_id=1, taken_at=1)
        db.add(row)
        db.flush()
        body = '{"reading_id":1,"raw_text":"00010.20","candidate":"10.20","confidence":"1"}'
        with pytest.raises(HTTPException):
            accept_result(db, body.replace('"1"', '"1.01"'))
        accept_result(db, body)
        with pytest.raises(HTTPException):
            accept_result(db, body)
        assert row.ocr_units == 1020 and row.status == "ready"
