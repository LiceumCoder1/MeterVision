"""Один потребитель очереди readings на процесс. Запускать один Uvicorn worker."""

import json
import logging
from threading import Event, Thread
from time import perf_counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.history import record_ocr
from app.storage.models import Meter, Reading, ReadingImage
from .scales import Layout, calibrated
from .net import Networks, MODEL_ID
from .pipeline import Rejected, recognize, decode

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, engine, factory=Networks):
        self.engine = engine
        self.factory = factory
        self.net = None
        self.progress = None
        self.current_id = None
        self.stop = Event()
        self.thread = Thread(target=self.loop, daemon=True, name="meter-ocr")

    def loop(self):
        while not self.stop.is_set():
            try:
                if not self.process_one():
                    self.stop.wait(0.5)
            except Exception:
                self.current_id = None
                log.exception("Ошибка очереди OCR")
                self.stop.wait(2)

    def process_one(self):
        with Session(self.engine) as db:
            row = db.scalar(
                select(Reading)
                .where(Reading.status == "queued")
                .order_by(Reading.id)
                .limit(1)
            )
            if row is None:
                return False
            meter = db.get(Meter, row.meter_id)
            config = (meter.digits, meter.scale, meter.serial)
            key, region = row.id, row.ocr_region
            mechanism, layout = meter.mechanism, meter.calibration
            images = list(
                db.scalars(
                    select(ReadingImage.id)
                    .where(ReadingImage.reading_id == key)
                    .order_by(ReadingImage.id)
                )
            )
        self.progress = None
        self.current_id = key
        started = perf_counter()
        result = None
        failure = Rejected("missing_photo", "Снимок не найден")
        details = {
            "model": "radial-v1" if mechanism in ("dial", "mixed") else MODEL_ID,
            "frames": [],
        }
        reference = None
        for index, image_id in enumerate(images):
            ready = sum(f["status"] == "ready" for f in details["frames"])
            self.progress = dict(
                reading_id=str(key),
                total=len(images),
                ready=ready,
                failed=index - ready,
            )
            frame = {"photo_id": str(image_id)}
            details["frames"].append(frame)
            try:
                if mechanism in ("dial", "mixed") and not layout:
                    raise Rejected(
                        "calibration", "Выделите шкалы и сохраните калибровку"
                    )
                with Session(self.engine) as db:
                    content = db.scalar(
                        select(ReadingImage.content).where(ReadingImage.id == image_id)
                    )
                if mechanism != "dial" and self.net is None:
                    self.net = self.factory()
                if layout:
                    settings = Layout.model_validate_json(layout)
                    if (
                        reference is None
                        and settings.reference_id
                        and settings.reference_id != image_id
                    ):
                        with Session(self.engine) as db:
                            original = db.scalar(
                                select(ReadingImage.content)
                                .join(Reading)
                                .where(
                                    ReadingImage.id == settings.reference_id,
                                    Reading.meter_id == row.meter_id,
                                )
                            )
                        if original:
                            reference = decode(original)[0]
                            del original
                    candidate = calibrated(
                        self.net, content, *config, settings, reference
                    )
                else:
                    candidate = recognize(
                        self.net,
                        content,
                        *config,
                        roi=json.loads(region) if region and index == 0 else None,
                    )
                frame.update(
                    status="ready",
                    raw=candidate.raw,
                    value=candidate.value,
                    confidence=candidate.confidence,
                    warnings=candidate.warnings,
                    box=candidate.box,
                )
                if result is None or (
                    not region
                    and float(candidate.confidence) > float(result.confidence)
                ):
                    result = candidate
                    details.update(
                        box=result.box,
                        warnings=list(result.warnings),
                        photo_id=str(image_id),
                        model=result.model,
                    )
                continue
            except Rejected as error:
                failure = error
            except FileNotFoundError:
                failure = Rejected("weights_missing", "Не установлены веса OCR")
            except Exception:
                log.exception("Ошибка модели для задания %s", key)
                failure = Rejected("engine", "Ошибка движка распознавания")
            frame.update(status="failed", message=str(failure), code=failure.code)
        if (
            result
            and len({f.get("value") for f in details["frames"] if f.get("value")}) > 1
        ):
            details["warnings"].append(
                "На снимках разные результаты. Сверьте показание вручную"
            )
        details["elapsed_ms"] = round((perf_counter() - started) * 1000)
        with Session(self.engine) as db, db.begin():
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = db.get(Reading, key)
            if not row or row.status != "queued" or row.ocr_region != region:
                self.current_id = None
                return True
            if db.get(Meter, row.meter_id).calibration != layout:
                self.current_id = None
                return True
            if result is None:
                row.status = "failed"
                row.error_code = failure.code
                details["message"] = str(failure)
            else:
                record_ocr(db, key, result.raw, result.value, result.confidence)
            row.ocr_details = json.dumps(details, ensure_ascii=False)
        self.current_id = None
        return True
