import json
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from tempfile import SpooledTemporaryFile
from typing import Annotated, Literal

from fastapi import (
    APIRouter,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import StreamingResponse
from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, select, insert, literal
from pydantic import Field
from app.vision.scales import Layout
from app.vision.pipeline import decode, Rejected
from starlette.background import BackgroundTask

from app.api.auth import Actor, audit
from app.api.common import (
    DB,
    ID,
    Amount,
    Input,
    Instant,
    Paging,
    fail,
    iso,
    order,
    timestamp,
)
from app.api.meters import get_meter, revision
from app.contracts.export import HistoryRow, MeterMeta
from app.services.history import confirm, confirmed, number, units
from app.storage.models import Anomaly, Reading, ReadingImage

router = APIRouter()


class Confirmation(Input):
    photo_id: ID | None = None
    revision: ID
    taken_at: Instant
    value: Amount


class Correction(Input):
    revision: ID
    value: Amount
    taken_at: Instant | None = None


def get_photo(db, actor, photo_id):
    photo = db.get(ReadingImage, photo_id)
    if not photo:
        fail(404, "not_found", "Снимок не найден")
    r = db.get(Reading, photo.reading_id)
    m = get_meter(db, actor, r.meter_id, owner=True)
    return photo, r, m


def photo_data(photo, r, m):
    return dict(
        photo_id=str(photo.id),
        reading_id=str(r.id),
        status=r.status,
        raw_text=r.raw_text,
        candidate=number(r.ocr_units, m.scale),
        confidence=number(r.confidence_ppm, 6),
        error_code=r.error_code,
        ocr=json.loads(r.ocr_details) if r.ocr_details else None,
        taken_at=iso(r.taken_at),
        uploaded_at=iso(photo.created_at),
    )


def verify_image(file):
    data = file.file.read(10_000_001)
    if len(data) > 10_000_000:
        fail(413, "too_large", "Размер фото превышает 10 МБ")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as img:
            if img.width * img.height > 16_000_000 or getattr(
                img, "is_animated", False
            ):
                fail(413, "too_large", "Нужен один кадр до 16 Мп")
            mime = Image.MIME[img.format]
            img.load()
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        UnidentifiedImageError,
    ):
        fail(415, "invalid_image", "Нужен читаемый JPEG или PNG")
    return data, mime


@router.post("/meters/{meter_id}/photos", status_code=202)
def upload(
    meter_id: ID,
    actor: Actor,
    db: DB,
    files: Annotated[list[UploadFile], File()],
    taken_at: Annotated[list[str], Form()],
    group: Annotated[bool, Form()] = False,
):
    m = get_meter(db, actor, meter_id, owner=True, active=True)
    if not 1 <= len(files) <= 8 or len(taken_at) != (1 if group else len(files)):
        fail(422, "batch", "Нужно до 8 фото с датами")
    items = []
    shared = None
    for i, file in enumerate(files):
        try:
            stamp = timestamp(taken_at[0 if group else i])
            data, mime = verify_image(file)
            digest = sha256(data).hexdigest()
            duplicate = db.scalar(
                select(ReadingImage.id)
                .join(Reading)
                .where(
                    Reading.meter_id == m.id,
                    ReadingImage.digest == digest,
                    Reading.taken_at == stamp,
                )
            )
            if duplicate:
                fail(409, "duplicate_photo", "Фото уже загружено на эту дату")
            if not group or shared is None:
                if (
                    db.scalar(
                        select(func.count())
                        .select_from(Reading)
                        .where(
                            Reading.status == "queued", Reading.author_id == actor.id
                        )
                    )
                    >= 8
                ):
                    fail(429, "queue_full", "Очередь распознавания заполнена")
                shared = Reading(
                    meter_id=m.id,
                    author_id=actor.id,
                    editor_id=actor.id,
                    taken_at=stamp,
                )
                db.add(shared)
                db.flush()
            photo = ReadingImage(
                reading_id=shared.id, content=data, mime=mime, digest=digest
            )
            db.add(photo)
            db.flush()
            items.append(photo_data(photo, shared, m))
        except HTTPException as exc:
            if len(files) == 1:
                raise
            items.append(dict(error=exc.detail, status_code=exc.status_code))
    return dict(items=items)


@router.get("/photos/{photo_id}")
def photo_status(photo_id: ID, actor: Actor, db: DB, request: Request):
    photo, row, meter = get_photo(db, actor, photo_id)
    worker = getattr(request.app.state, "worker", None)
    processing = (
        row.status == "queued" and getattr(worker, "current_id", None) == row.id
    )
    progress = getattr(worker, "progress", None)
    return dict(
        **photo_data(photo, row, meter),
        meter_id=str(meter.id),
        processing=processing,
        progress=progress
        if processing and progress and progress["reading_id"] == str(row.id)
        else None,
    )


@router.get("/photos/{photo_id}/content")
def photo_content(photo_id: ID, actor: Actor, db: DB):
    photo, _, _ = get_photo(db, actor, photo_id)
    return Response(content=photo.content, media_type=photo.mime)


def history_query(m):
    # LAG вычисляется до ограничения по дате, фильтров и пагинации.
    prev = (
        select(
            Reading.id.label("rid"),
            func.lag(Reading.value_units)
            .over(order_by=Reading.taken_at)
            .label("previous"),
        )
        .where(Reading.meter_id == m.id, Reading.status == "confirmed")
        .subquery()
    )
    return select(Reading, prev.c.previous).join(prev, Reading.id == prev.c.rid)


def period(stmt, start, end):
    if start:
        stmt = stmt.where(Reading.taken_at >= timestamp(start))
    if end:
        stmt = stmt.where(Reading.taken_at < timestamp(end))
    if start and end and timestamp(start) >= timestamp(end):
        fail(422, "range", "Проверьте границы периода")
    return stmt


def serialize(db, m, rows):
    ids = [r.id for r, _ in rows]
    photos = {key: [] for key in ids}
    events = {key: [] for key in ids}
    for rid, pid in db.execute(
        select(ReadingImage.reading_id, ReadingImage.id)
        .where(ReadingImage.reading_id.in_(ids))
        .order_by(ReadingImage.id)
    ):
        photos[rid].append(str(pid))
    if m.analyzed_policy_id:
        for a in db.scalars(
            select(Anomaly).where(
                Anomaly.reading_id.in_(ids), Anomaly.policy_id == m.analyzed_policy_id
            )
        ):
            events[a.reading_id].append(dict(kind=a.kind, message=a.message))
    return [
        dict(
            id=str(r.id),
            meter_id=str(m.id),
            photo_ids=photos[r.id],
            ocr=json.loads(r.ocr_details) if r.ocr_details else None,
            error_code=r.error_code,
            taken_at=iso(r.taken_at),
            uploaded_at=iso(r.created_at),
            confirmed_at=iso(r.confirmed_at),
            status=r.status,
            raw_text=r.raw_text,
            candidate=number(r.ocr_units, m.scale),
            value=number(r.value_units, m.scale),
            confidence=number(r.confidence_ppm, 6),
            corrected=r.corrected,
            author_id=str(r.author_id),
            editor_id=str(r.editor_id),
            consumption=number(r.value_units - prev, m.scale)
            if prev is not None
            else None,
            analysis_status="complete" if m.analyzed_policy_id else "pending",
            events=events[r.id],
            revision=m.revision,
        )
        for r, prev in rows
    ]


def single(db, m, r):
    return serialize(
        db, m, [db.execute(history_query(m).where(Reading.id == r.id)).one()]
    )[0]


@router.post("/meters/{meter_id}/readings", status_code=201)
def add(
    meter_id: ID,
    body: Confirmation,
    actor: Actor,
    db: DB,
    request: Request,
    response: Response,
):
    m = get_meter(db, actor, meter_id, owner=True, active=True)
    value = units(body.value, m.scale, m.digits)
    stamp = timestamp(body.taken_at)
    if body.photo_id is not None:
        _, r, source = get_photo(db, actor, body.photo_id)
        if source.id != m.id:
            fail(404, "not_found", "Снимок не найден")
        if r.status == "confirmed" and (r.taken_at, r.value_units) == (stamp, value):
            response.status_code = 200
            return single(db, m, r)
        if r.status not in {"ready", "failed"}:
            fail(409, "photo_state", "Проверьте состояние фото")
    else:
        r = Reading(
            meter_id=m.id, author_id=actor.id, editor_id=actor.id, taken_at=stamp
        )
        db.add(r)
        db.flush()
    revision(m, body.revision)
    confirm(db, m, r, actor, stamp, value, request.app.state.analyzer)
    audit(db, actor, "reading.confirm", r.id, meter=m.id, value=body.value, corrected=r.corrected)
    return single(db, m, r)


@router.patch("/meters/{meter_id}/readings/{reading_id}")
def change(
    meter_id: ID,
    reading_id: ID,
    body: Correction,
    actor: Actor,
    db: DB,
    request: Request,
):
    m = get_meter(db, actor, meter_id, owner=True, active=True)
    revision(m, body.revision)
    r = db.scalar(confirmed(m).where(Reading.id == reading_id))
    if not r:
        fail(404, "not_found", "Показание не найдено")
    audit(
        db,
        actor,
        "reading.edit",
        r.id,
        before=number(r.value_units, m.scale),
        before_time=iso(r.taken_at),
        after=body.value,
        after_time=body.taken_at or iso(r.taken_at),
    )
    confirm(
        db,
        m,
        r,
        actor,
        timestamp(body.taken_at) if body.taken_at else r.taken_at,
        units(body.value, m.scale, m.digits),
        request.app.state.analyzer,
    )
    return single(db, m, r)


@router.get("/meters/{meter_id}/readings")
def history(
    meter_id: ID,
    actor: Actor,
    db: DB,
    page: Paging,
    start: Instant | None = Query(None, alias="from"),
    to: Instant | None = None,
    corrected: bool | None = None,
    q: str = Query("", max_length=150),
    sort: Literal["taken_at", "value", "uploaded_at"] = "taken_at",
    direction: Literal["asc", "desc"] = "asc",
):
    m = get_meter(db, actor, meter_id)
    query = period(history_query(m), start, to)
    if corrected is not None:
        query = query.where(Reading.corrected == corrected)
    if q:
        query = query.where(Reading.raw_text.contains(q, autoescape=True))
    key = {
        "taken_at": Reading.taken_at,
        "value": Reading.value_units,
        "uploaded_at": Reading.created_at,
    }[sort]
    rows = db.execute(
        order(query, key, direction, Reading.id)
        .offset(page.cursor)
        .limit(page.limit + 1)
    ).all()
    return dict(
        items=serialize(db, m, rows[: page.limit]),
        revision=m.revision,
        next_cursor=str(page.cursor + page.limit) if len(rows) > page.limit else None,
    )


@router.get("/meters/{meter_id}/export")
def export_history(
    meter_id: ID,
    format: Literal["csv", "xlsx"],
    actor: Actor,
    db: DB,
    request: Request,
    start: Instant | None = Query(None, alias="from"),
    to: Instant | None = None,
):
    m = get_meter(db, actor, meter_id)
    writer = request.app.state.writer
    if writer is None:
        fail(503, "export_missing", "Модуль экспорта ещё не установлен")
    query = (
        period(history_query(m), start, to)
        .order_by(Reading.taken_at)
        .execution_options(yield_per=100)
    )
    meta = MeterMeta(m.serial, m.kind, m.unit, m.digits, m.scale)
    rows = (
        HistoryRow(
            datetime.fromtimestamp(r.taken_at, UTC),
            r.raw_text or "",
            Decimal(r.value_units).scaleb(-m.scale),
            r.corrected,
            Decimal(r.value_units - prev).scaleb(-m.scale)
            if prev is not None
            else None,
        )
        for r, prev in db.execute(query)
    )
    stream = SpooledTemporaryFile(max_size=1_000_000)
    try:
        writer(meta, rows, format, stream)
        if not stream.seek(0, 2):
            raise ValueError
        stream.seek(0)
    except Exception:
        stream.close()
        fail(503, "export_failed", "Ошибка экспорта")
    mime = (
        "text/csv"
        if format == "csv"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return StreamingResponse(
        iter(lambda: stream.read(65536), b""),
        media_type=mime,
        headers={"Content-Disposition": f"attachment; filename=meter-{m.id}.{format}"},
        background=BackgroundTask(stream.close),
    )


class Region(Input):
    x: int = Field(strict=True, ge=0)
    y: int = Field(strict=True, ge=0)
    width: int = Field(strict=True, ge=24)
    height: int = Field(strict=True, ge=10)


@router.post("/photos/{photo_id}/retry", status_code=202)
def retry(photo_id: ID, body: Region, db: DB, actor: Actor):
    photo, previous, meter = get_photo(db, actor, photo_id)
    if meter.status != "active" or previous.status not in {"ready", "failed"}:
        fail(
            409, "photo_state", "Повтор доступен после завершения OCR до подтверждения"
        )
    if (
        db.scalar(
            select(func.count())
            .select_from(Reading)
            .where(Reading.author_id == actor.id, Reading.status == "queued")
        )
        >= 8
    ):
        fail(429, "queue_full", "Очередь распознавания заполнена")
    box = [body.x, body.y, body.width, body.height]
    try:
        decode(photo.content, box)
    except Rejected as exc:
        fail(422, exc.code, str(exc))
    # Новый черновик сохраняет неизменными исходные данные предыдущего OCR.
    draft = Reading(
        meter_id=meter.id,
        author_id=actor.id,
        editor_id=actor.id,
        taken_at=previous.taken_at,
        ocr_region=json.dumps(box),
    )
    db.add(draft)
    db.flush()
    copy = ReadingImage(
        reading_id=draft.id, digest=photo.digest, mime=photo.mime, content=photo.content
    )
    db.add(copy)
    db.flush()
    # Копируем остальные снимки внутри SQLite без загрузки пакета в Python.
    db.execute(
        insert(ReadingImage.__table__).from_select(
            ["reading_id", "digest", "mime", "content", "created_at"],
            select(
                literal(draft.id),
                ReadingImage.digest,
                ReadingImage.mime,
                ReadingImage.content,
                ReadingImage.created_at,
            ).where(
                ReadingImage.reading_id == previous.id, ReadingImage.id != photo.id
            ),
        )
    )
    audit(db, actor, "photo.retry", copy.id, previous=str(photo.id), box=box)
    return photo_data(copy, draft, meter)


class CalibrationRequest(Input):
    revision: ID
    photo_id: ID
    layout: Layout


@router.get("/meters/{meter_id}/calibration")
def calibration(meter_id: ID, actor: Actor, db: DB):
    m = get_meter(db, actor, meter_id, owner=True)
    return dict(
        revision=m.revision,
        layout=Layout.model_validate_json(m.calibration).model_dump(
            exclude={"reference_id"}
        )
        if m.calibration
        else None,
    )


@router.put("/meters/{meter_id}/calibration")
def calibrate(meter_id: ID, body: CalibrationRequest, actor: Actor, db: DB):
    m = get_meter(db, actor, meter_id, owner=True, active=True)
    revision(m, body.revision)
    photo, _, source = get_photo(db, actor, body.photo_id)
    if source.id != m.id:
        fail(422, "photo", "Фото другого прибора")
    layout = body.layout
    try:
        layout.check(m.digits, m.scale, m.mechanism)
        if decode(photo.content)[1][2:] != (layout.width, layout.height):
            raise ValueError("Неверные размеры снимка")
    except ValueError as exc:
        fail(422, "calibration", str(exc))
    layout.reference_id = photo.id
    m.calibration = layout.model_dump_json()
    m.revision += 1
    audit(db, actor, "meter.calibration", m.id, faces=len(layout.faces))
    return dict(revision=m.revision)
