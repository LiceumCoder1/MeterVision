import json
import secrets
from hashlib import sha256
from typing import Annotated, Literal
from unicodedata import normalize

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import Field, StrictBool
from sqlalchemy import delete, func, select

from app.api.common import DB, ID, Input, Instant, Paging, fail, iso, order, timestamp
from app.storage.models import (
    AuditLog,
    Bootstrap,
    LoginSession,
    Meter,
    Reading,
    User,
    now,
)

router = APIRouter()
hasher = PasswordHasher(time_cost=3, memory_cost=32768, parallelism=1)
Role = Literal["admin", "user"]
TTL = 12 * 3600


def digest(value):
    return sha256(value.encode()).hexdigest()


def audit(db, user, action, target, **details):
    db.add(
        AuditLog(
            actor_id=user.id,
            action=action,
            target_id=target,
            details=json.dumps(details, ensure_ascii=False, default=str),
        )
    )


def public(user):
    return dict(
        id=str(user.id),
        login=user.login,
        role=user.role,
        blocked=user.blocked,
        created_at=iso(user.created_at),
    )


class Credentials(Input):
    login: str = Field(min_length=3, max_length=64, pattern=r"^[\p{L}\p{N}_.-]+$")
    password: str = Field(min_length=10, max_length=128)

    @property
    def key(self):
        return normalize("NFKC", self.login).casefold()


class Registration(Credentials):
    invite: str | None = Field(default=None, min_length=24, max_length=128)


class Access(Input):
    revision: ID | None = None
    role: Role | None = None
    blocked: StrictBool | None = None


def current(
    request: Request,
    db: DB,
    csrf: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    token = request.cookies.get("mv_session", "")
    session = db.scalar(
        select(LoginSession).where(
            LoginSession.token_hash == digest(token), LoginSession.expires_at > now()
        )
    )
    if not session:
        fail(401, "unauthorized", "Нужно войти")
    user = db.get(User, session.user_id)
    if user.blocked:
        fail(403, "blocked", "Доступ заблокирован")
    if request.method not in {"GET", "HEAD"}:
        if not secrets.compare_digest(session.csrf_hash, digest(csrf or "")):
            fail(403, "csrf", "Ошибка проверки CSRF")
    request.state.session = session
    return user


Actor = Annotated[User, Depends(current)]


def admin(actor: Actor):
    if actor.role != "admin":
        fail(403, "forbidden", "Требуются права администратора")
    return actor


Admin = Annotated[User, Depends(admin)]


@router.post("/users", status_code=201)
def register(body: Registration, db: DB):
    role = "user"
    if body.invite is not None:
        invite = db.get(Bootstrap, 1)
        if (
            not invite
            or invite.used_at is not None
            or not secrets.compare_digest(invite.invite_hash, digest(body.invite))
            or db.scalar(select(User.id).where(User.role == "admin"))
        ):
            fail(403, "invite_invalid", "Приглашение недействительно")
        role = "admin"
        invite.used_at = now()
    if db.scalar(select(User.id).where(User.login_norm == body.key)):
        fail(409, "login_taken", "Логин занят", "login")
    user = User(
        login=body.login,
        login_norm=body.key,
        role=role,
        password_hash=hasher.hash(body.password),
    )
    db.add(user)
    db.flush()
    if role == "admin":
        audit(db, user, "admin.bootstrap", user.id)
    return public(user)


@router.post("/sessions")
def login(body: Credentials, db: DB, response: Response, request: Request):
    user = db.scalar(select(User).where(User.login_norm == body.key))
    try:
        if not user:
            hasher.hash(body.password)
            raise VerifyMismatchError
        hasher.verify(user.password_hash, body.password)
    except VerifyMismatchError:
        fail(401, "invalid_credentials", "Неверный логин или пароль")
    if user.blocked:
        fail(403, "blocked", "Доступ заблокирован")
    audit(db, user, "session.login", user.id)
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    db.execute(
        delete(LoginSession).where(
            (LoginSession.expires_at <= now())
            | (LoginSession.token_hash == digest(request.cookies.get("mv_session", "")))
        )
    )
    db.add(
        LoginSession(
            user_id=user.id,
            token_hash=digest(token),
            csrf_hash=digest(csrf),
            expires_at=now() + TTL,
        )
    )
    response.set_cookie(
        "mv_session",
        token,
        max_age=TTL,
        secure=request.app.state.secure,
        httponly=True,
        samesite="lax",
    )
    response.set_cookie(
        "mv_csrf", csrf, max_age=TTL, secure=request.app.state.secure, samesite="lax"
    )
    return dict(**public(user), csrf=csrf)


@router.get("/sessions/current")
def me(actor: Actor):
    return public(actor)


@router.delete("/sessions/current", status_code=204)
def logout(request: Request, response: Response, db: DB, actor: Actor):
    db.delete(request.state.session)
    response.delete_cookie("mv_session")
    response.delete_cookie("mv_csrf")


@router.get("/admin/users")
def users(
    db: DB,
    actor: Admin,
    page: Paging,
    q: str = Query("", max_length=64),
    role: Role | None = None,
    blocked: bool | None = None,
    sort: Literal["id", "login", "created_at"] = "id",
    direction: Literal["asc", "desc"] = "asc",
):
    query = select(User).where(
        User.login_norm.contains(normalize("NFKC", q).casefold(), autoescape=True)
    )
    if role:
        query = query.where(User.role == role)
    if blocked is not None:
        query = query.where(User.blocked == blocked)
    result = page.apply(
        db,
        order(query, getattr(User, sort), direction, User.id),
        lambda u: dict(**public(u), revision=u.revision),
    )
    ids = [int(u["id"]) for u in result["items"]]
    stats = {
        str(uid): (meters, readings)
        for uid, meters, readings in db.execute(
            select(
                Meter.owner_id,
                func.count(func.distinct(Meter.id)),
                func.count(Reading.id),
            )
            .outerjoin(
                Reading,
                (Reading.meter_id == Meter.id) & (Reading.status == "confirmed"),
            )
            .where(Meter.owner_id.in_(ids))
            .group_by(Meter.owner_id)
        )
    }
    for u in result["items"]:
        u["meters"], u["confirmed"] = stats.get(u["id"], (0, 0))
    return result


@router.patch("/admin/users/{user_id}")
def update_user(user_id: ID, body: Access, db: DB, actor: Admin):
    user = db.get(User, user_id)
    if not user:
        fail(404, "not_found", "Пользователь не найден")
    if body.revision is not None and body.revision != user.revision:
        fail(409, "conflict", "Права уже изменены. Обновите список")
    changes = body.model_dump(exclude_none=True, exclude={"revision"})
    if not changes:
        fail(422, "empty", "Нет изменений")
    before = public(user)
    user.revision += 1
    for k, v in changes.items():
        setattr(user, k, v)
    db.flush()
    if not db.scalar(
        select(func.count())
        .select_from(User)
        .where(User.role == "admin", User.blocked.is_(False))
    ):
        fail(409, "last_admin", "Нужен хотя бы один активный администратор")
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    audit(db, actor, "user.access", user.id, before=before, after=public(user))
    return public(user)


@router.get("/admin/audit")
def logs(
    db: DB,
    actor: Admin,
    page: Paging,
    actor_id: ID | None = None,
    action: str | None = None,
    start: Instant | None = Query(None, alias="from"),
    to: Instant | None = None,
):
    query = select(AuditLog, User.login).join(User).order_by(AuditLog.id.desc())
    if start:
        query = query.where(AuditLog.created_at >= timestamp(start))
    if to:
        query = query.where(AuditLog.created_at < timestamp(to))
    if start and to and timestamp(start) >= timestamp(to):
        fail(422, "range", "Проверьте границы периода")
    if actor_id:
        query = query.where(AuditLog.actor_id == actor_id)
    if action:
        query = query.where(AuditLog.action == action)
    rows = db.execute(query.offset(page.cursor).limit(page.limit + 1)).all()
    return dict(
        items=[
            dict(
                id=str(e.id),
                actor_id=str(e.actor_id),
                login=login,
                action=e.action,
                target_id=str(e.target_id),
                details=safe_details(json.loads(e.details)),
                created_at=iso(e.created_at),
            )
            for e, login in rows[: page.limit]
        ],
        next_cursor=str(page.cursor + page.limit) if len(rows) > page.limit else None,
    )


def safe_details(value):
    allowed = {
        "before",
        "after",
        "id",
        "role",
        "blocked",
        "login",
        "kind",
        "serial",
        "location",
        "name",
        "owner_id",
        "revision",
        "status",
        "scale",
        "digits",
        "integer_digits",
        "unit",
        "mechanism",
        "installed_on",
        "created_at",
        "archived_at",
        "growth_percent",
        "min_seconds",
        "max_seconds",
        "value",
        "meter",
        "before_time",
        "after_time",
        "previous",
        "box",
        "corrected",
    }
    if isinstance(value, dict):
        return {k: safe_details(v) for k, v in value.items() if k in allowed}
    if isinstance(value, list):
        return [safe_details(v) for v in value]
    return value
