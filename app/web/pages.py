"""HTML оболочка, личные события и состояние очереди."""

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from sqlalchemy import func, select

from app.api.auth import Actor, Admin, public
from app.api.common import DB, ID, iso
from app.api.meters import get_meter
from app.storage.models import AuditLog, Notification, Reading, ReadingImage

ROOT = Path(__file__).parent


def activity(db: DB, actor: Actor):
    logs = db.scalars(
        select(AuditLog)
        .where(AuditLog.actor_id == actor.id, AuditLog.action!="session.login")
        .order_by(AuditLog.id.desc())
        .limit(5)
    )
    return {
        "actions": [
            {"action": a.action, "created_at": iso(a.created_at)} for a in logs
        ],
        "queued": db.scalar(
            select(func.count(ReadingImage.id))
            .join(Reading)
            .where(Reading.author_id == actor.id, Reading.status == "queued")
        ),
        "unread": db.scalar(
            select(func.count(Notification.id)).where(
                Notification.user_id == actor.id, Notification.active, Notification.read_at.is_(None)
            )
        ),
    }


def mount(app, directory, api):
    router = APIRouter()
    app.get(api + "/activity")(activity)
    app.mount("/static", StaticFiles(directory=ROOT / "static"))
    templates = Environment(
        loader=FileSystemLoader(
            [ROOT / "templates"] + ([directory] if directory else [])
        ),
        autoescape=True,
        undefined=StrictUndefined,
    )

    def render(request, page, actor=None, meter="", template="page.html", status=200):
        html = templates.get_template(template).render(
            page=page,
            section=request.url.path.split("/")[-1] if page=="admin" else "",
            viewer=public(actor) if actor else None,
            csrf_token=request.cookies.get("mv_csrf", "") if actor else "",
            meter_id=str(meter),
            api_base=api,
            analysis=bool(directory),
        )
        return HTMLResponse(html, status_code=status)

    @router.get("/login")
    @router.get("/register")
    def credentials(request: Request):
        return render(request, request.url.path[1:], template="auth.html")

    @router.get("/")
    @router.get("/capture")
    @router.get("/history")
    @router.get("/notifications")
    @router.get("/profile")
    def page(request: Request, actor: Actor):
        return render(request, request.url.path[1:] or "home", actor)

    @router.get("/admin/integrations")
    def integrations(request: Request,actor:Admin):
        return render(request,"admin",actor,template="integrations.html")

    @router.get("/admin/users")
    @router.get("/admin/readings")
    @router.get("/admin/anomalies")
    @router.get("/admin/policy")
    @router.get("/admin/reports")
    @router.get("/admin/audit")
    @router.get("/admin")
    def admin_page(request: Request, actor: Admin):
        return render(request, "admin", actor, template="admin.html")

    @router.get("/meters/{meter_id}/history")
    def history(request: Request, actor: Actor, meter_id: ID, db: DB):
        get_meter(db, actor, meter_id)
        return render(request, "history", actor, meter_id)

    @router.get("/meters")
    def render_directory(request: Request, actor: Actor):
        if not directory:
            return render(request, "meters", actor, status=503)
        return render(request, "meters", actor, template="index.html")

    app.include_router(router, include_in_schema=False)
