"""Одна короткая транзакция на захват, другая на квитанцию."""

import json
import logging
import os
from threading import Thread, Event
from http.client import HTTPConnection, HTTPSConnection, HTTPException
from urllib.parse import urlsplit
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.common import iso
from app.storage.models import BillingEvent as Job, now

log = logging.getLogger(__name__)


class Delivery:
    def __init__(self, engine):
        self.engine = engine
        self.stop = Event()
        self.thread = Thread(target=self.loop, daemon=True, name="billing")
        self.secret = os.getenv("MV_BILLING_SECRET", "")
        self.host = None
        self.health = "Не настроено"
        try:
            u = urlsplit(os.getenv("MV_BILLING_URL", ""))
            if (
                not u.hostname
                or u.username
                or u.password
                or u.path not in ("", "/")
                or u.query
                or u.fragment
            ):
                return
            if u.scheme != "https" and not (
                u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1")
            ):
                return
            if (
                len(self.secret) < 32
                or not self.secret.isascii()
                or not self.secret.isprintable()
            ):
                return
            self.port = u.port
            self.client = HTTPSConnection if u.scheme == "https" else HTTPConnection
            self.host = u.hostname
            self.health = "Проверка связи"
        except ValueError:
            return

    def request(self, payload=None):
        conn = self.client(self.host, self.port, timeout=3)
        try:
            if payload:
                conn.request(
                    "POST",
                    "/api/v1/readings",
                    payload,
                    {
                        "Content-Type": "application/json",
                        "Authorization": "Bearer " + self.secret,
                    },
                )
            else:
                conn.request("GET", "/health")
            r = conn.getresponse()
            if r.status != 200:
                return r.status, None
            return r.status, json.loads(r.read(2048))
        finally:
            conn.close()

    def loop(self):
        check = 0
        while not self.stop.is_set():
            try:
                if now() >= check:
                    check = now() + 20
                    try:
                        self.health = (
                            "Доступен"
                            if self.request() == (200, {"status": "ok"})
                            else "Ошибка проверки"
                        )
                    except (OSError, ValueError, HTTPException):
                        self.health = "Нет связи"
                if not self.process():
                    self.stop.wait(1)
            except Exception:
                log.exception("Ошибка очереди доставки")
                self.stop.wait(3)

    def process(self):
        with Session(self.engine) as db, db.begin():
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            job = db.scalar(
                select(Job)
                .where(
                    Job.status.in_(("pending", "retry", "sending")),
                    Job.next_at <= now(),
                    Job.payload.is_not(None),
                )
                .order_by(Job.next_at, Job.id)
                .limit(1)
            )
            if not job:
                return False
            data = json.loads(job.payload)
            data.setdefault("sent_at", iso(now()))
            job.payload = payload = json.dumps(data)
            job.status = "sending"
            job.attempts += 1
            job.next_at = now() + 30
            key, attempt = job.id, job.attempts
        error = ack = None
        permanent = False
        try:
            code, reply = self.request(payload)
            if code != 200:
                error = f"HTTP {code}"
                permanent = 400 <= code < 500 and code not in (408, 429)
            elif (
                not isinstance(reply, dict)
                or reply.get("event_id") != data["event_id"]
                or reply.get("status") not in ("accepted", "duplicate")
            ):
                error = "Некорректная квитанция"
            else:
                ack = json.dumps(
                    dict(status=reply["status"], event_id=data["event_id"])
                )
        except (OSError, ValueError, HTTPException) as exc:
            error = "Ошибка связи · " + type(exc).__name__
        self.health = error or "Доступен"
        with Session(self.engine) as db, db.begin():
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            job = db.get(Job, key)
            if job.status != "sending" or job.attempts != attempt:
                return True
            job.response = ack
            job.last_error = error
            if error:
                job.status = "failed" if permanent or attempt >= 5 else "retry"
                job.next_at = now() + min(300, 2 ** min(attempt, 9))
                log.warning("Событие %s, попытка %s: %s", key, attempt, error)
            else:
                job.status = "sent"
                job.delivered_at = now()
        return True
