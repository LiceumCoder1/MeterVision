from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import func, or_, select

from app.api.auth import Actor, audit
from app.api.common import DB, ID, Input, Paging, fail, iso, order
from app.storage.models import Meter, Reading, User, now

router = APIRouter()
Kind = Literal["water", "electricity"]
Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=150, pattern=r"^[^\x00-\x1f]+$"
    ),
]
Digits = Annotated[int, Field(strict=True, ge=1, le=15)]
Scale = Annotated[int, Field(strict=True, ge=0, le=14)]
State = Literal["active", "inactive"]
UNITS = {"water": "м³", "electricity": "кВт·ч"}


class Fields(Input):
    name: Label | None = None
    integer_digits: Digits | None = None
    digits: Digits | None = None
    unit: Literal["м³", "кВт·ч"] | None = None
    mechanism: Literal["analog", "dial", "roller", "mixed"] = "analog"
    installed_on: date | None = None
    status: State = "active"

    @model_validator(mode="after")
    def check_fields(self):
        for k in self.model_fields_set - {"installed_on"}:
            if getattr(self, k) is None:
                raise ValueError(f"{k} не может быть null")
        if self.installed_on and self.installed_on > date.today():
            raise ValueError("Будущая дата установки")
        return self


class Create(Fields):
    kind: Kind
    serial: Label
    location: Label
    owner_id: ID | None = None
    scale: Scale = 0


class Patch(Fields):
    revision: ID
    kind: Kind | None = None
    serial: Label | None = None
    location: Label | None = None
    scale: Scale | None = None


def get_meter(db, actor, meter_id, *, owner=False, active=False):
    m = db.get(Meter, meter_id)
    if not m or (actor.id != m.owner_id and (owner or actor.role != "admin")):
        fail(404, "not_found", "Прибор не найден")
    if active and m.status != "active":
        fail(409, "inactive", "Прибор не активен")
    return m


def revision(m, version):
    if m.revision != version or m.status == "archived":
        fail(409, "stale", "Прибор изменён или архивирован. Обновите данные")


def info(m):
    return dict(
        id=str(m.id),
        owner_id=str(m.owner_id),
        kind=m.kind,
        name=m.name,
        serial=m.serial,
        location=m.location,
        integer_digits=m.integer_digits,
        digits=m.digits,
        scale=m.scale,
        unit=m.unit,
        mechanism=m.mechanism,
        installed_on=m.installed_on,
        status=m.status,
        revision=m.revision,
        created_at=iso(m.created_at),
        archived_at=iso(m.archived_at),
    )


def update(db, m, body):
    data = body.model_dump(exclude_unset=True, exclude={"revision", "owner_id"})
    if not data:
        fail(422, "empty", "Нет изменений")
    scale = data.get("scale", m.scale or 0)
    whole = data.get("integer_digits", m.integer_digits)
    if "digits" in data:
        derived = data.pop("digits") - scale
        if "integer_digits" in data and derived != whole:
            fail(422, "digits", "Разрядность не совпадает", "digits")
        whole = derived
    if not whole or whole < 1 or whole + scale > 15:
        fail(422, "digits", "Проверьте разрядность", "digits")
    kind = data.get("kind", m.kind)
    if data.get("unit", UNITS[kind]) != UNITS[kind]:
        fail(422, "unit", "Единица не соответствует ресурсу", "unit")
    data.update(integer_digits=whole, scale=scale, unit=UNITS[kind])
    if m.id and (kind, whole, scale) != (m.kind, m.integer_digits, m.scale):
        if db.scalar(select(Reading.id).where(Reading.meter_id == m.id)):
            fail(
                409,
                "scale_locked",
                "После загрузки данных менять шкалу и ресурс нельзя",
            )
    if data.get("mechanism",m.mechanism)!=m.mechanism:m.calibration=None
    for k, v in data.items():
        setattr(m, k, v)
    if not m.name:
        m.name = m.serial
    if m.id:
        m.revision += 1
    db.add(m)
    db.flush()


@router.get("/meters")
def meters(
    db: DB,
    actor: Actor,
    page: Paging,
    q: str = Query("", max_length=150),
    kind: Kind | None = None,
    owner_id: ID | None = None,
    archived: bool = False,
    status: Literal["active", "inactive", "archived"] | None = None,
    sort: Literal[
        "name", "serial", "location", "created_at", "id", "installed_on"
    ] = "id",
    direction: Literal["asc", "desc"] = "asc",
):
    query = select(Meter)
    if actor.role != "admin":
        if owner_id and owner_id != actor.id:
            fail(403, "forbidden", "Недоступный владелец")
        owner_id = actor.id
    if owner_id:
        query = query.where(Meter.owner_id == owner_id)
    if kind:
        query = query.where(Meter.kind == kind)
    if status:
        query = query.where(Meter.status == status)
    elif not archived:
        query = query.where(Meter.archived_at.is_(None))
    if q:
        query = query.where(
            or_(
                *(
                    func.fold(c).contains(q.casefold(), autoescape=True)
                    for c in (Meter.name, Meter.serial, Meter.location)
                )
            )
        )
    return page.apply(db, order(query, getattr(Meter, sort), direction, Meter.id), info)


@router.post("/meters", status_code=201)
def create(body: Create, db: DB, actor: Actor):
    owner = body.owner_id or actor.id
    if owner != actor.id and actor.role != "admin":
        fail(403, "forbidden", "Нельзя назначить другого владельца")
    if not db.get(User, owner):
        fail(404, "not_found", "Пользователь не найден")
    m = Meter(owner_id=owner, mechanism=body.mechanism)
    update(db, m, body)
    audit(db, actor, "meter.create", m.id, after=info(m))
    return info(m)


@router.get("/meters/{meter_id}")
def detail(meter_id: ID, db: DB, actor: Actor):
    return info(get_meter(db, actor, meter_id))


@router.patch("/meters/{meter_id}")
def edit(meter_id: ID, body: Patch, db: DB, actor: Actor):
    m = get_meter(db, actor, meter_id)
    revision(m, body.revision)
    before = info(m)
    update(db, m, body)
    audit(db, actor, "meter.update", m.id, before=before, after=info(m))
    return info(m)


@router.delete("/meters/{meter_id}", status_code=204)
def archive(
    meter_id: ID,
    db: DB,
    actor: Actor,
    if_match: Annotated[str, Header(pattern=r'^([0-9]{1,18}|"[0-9]{1,18}")$')],
):
    m = get_meter(db, actor, meter_id)
    revision(m, int(if_match.strip('"')))
    m.status = "archived"
    m.archived_at = now()
    m.revision += 1
    audit(db, actor, "meter.archive", m.id, revision=m.revision)
