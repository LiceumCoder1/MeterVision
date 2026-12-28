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

from app.api.common import DB, ID, Input, Paging, fail, iso, order
from app.storage.models import AuditLog, Bootstrap, LoginSession, User, now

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
    return page.apply(db, order(query, getattr(User, sort), direction, User.id), public)


@router.patch("/admin/users/{user_id}")
def update_user(user_id: ID, body: Access, db: DB, actor: Admin):
    user = db.get(User, user_id)
    if not user:
        fail(404, "not_found", "Пользователь не найден")
    changes = body.model_dump(exclude_none=True)
    if not changes:
        fail(422, "empty", "Нет изменений")
    before = public(user)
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
):
    query = select(AuditLog).order_by(AuditLog.id.desc())
    if actor_id:
        query = query.where(AuditLog.actor_id == actor_id)
    if action:
        query = query.where(AuditLog.action == action)
    return page.apply(
        db,
        query,
        lambda e: dict(
            id=str(e.id),
            actor_id=str(e.actor_id),
            action=e.action,
            target_id=str(e.target_id),
            details=json.loads(e.details),
            created_at=iso(e.created_at),
        ),
    )
