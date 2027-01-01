import json
from fastapi import APIRouter, Request
from sqlalchemy import select, func
from app.api.auth import Admin, audit
from app.api.common import DB, ID, Paging, fail, iso
from app.storage.models import BillingEvent as Job

router = APIRouter(prefix="/admin/integrations")


@router.get("")
def events(actor: Admin, db: DB, page: Paging, request: Request):
    totals = dict(
        db.execute(select(Job.status, func.count()).group_by(Job.status)).all()
    )

    def render(j):
        return dict(
            id=str(j.id),
            payload=json.loads(j.payload or "{}"),
            created=iso(j.created_at),
            attempts=j.attempts,
            status=j.status,
            error=j.last_error,
            receipt=j.response,
            delivered=iso(j.delivered_at),
        )

    return dict(
        **page.apply(db, select(Job).order_by(Job.id.desc()), render),
        counts=totals,
        health=request.app.state.delivery.health,
        last=iso(db.scalar(select(func.max(Job.delivered_at)))),
        error=db.scalar(
            select(Job.last_error)
            .where(Job.last_error.is_not(None))
            .order_by(Job.next_at.desc())
            .limit(1)
        ),
    )


@router.patch("/{key}", status_code=204)
def retry(key: ID, actor: Admin, db: DB):
    j = db.get(Job, key)
    if not j or not j.payload or j.status not in ("retry", "failed"):
        fail(409, "state", "Повтор недоступен")
    audit(db, actor, "billing.retry", key, attempts=j.attempts)
    j.status = "pending"
    j.next_at = 0
    j.attempts = 0
