"""Один потребитель очереди readings на процесс. Запускать один Uvicorn worker."""
import json
import logging
from threading import Event, Thread
from time import perf_counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.history import record_ocr
from app.storage.models import Meter, Reading, ReadingImage
from .net import Networks, MODEL_ID
from .pipeline import Rejected, recognize

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, engine, factory=Networks):
        self.engine = engine
        self.factory = factory
        self.net = None
        self.current_id = None
        self.stop = Event()
        self.thread = Thread(target=self.loop, daemon=True, name="meter-ocr")

    def loop(self):
        while not self.stop.is_set():
            try:
                if not self.process_one():
                    self.stop.wait(.5)
            except Exception:
                self.current_id = None
                log.exception("Ошибка очереди OCR")
                self.stop.wait(2)

    def process_one(self):
        with Session(self.engine) as db:
            row = db.scalar(select(Reading).where(Reading.status=="queued").order_by(Reading.id).limit(1))
            if row is None:
                return False
            meter = db.get(Meter,row.meter_id)
            config = (meter.digits,meter.scale,meter.serial)
            key, region = row.id, row.ocr_region
            dial = meter.mechanism == "dial"
            images = list(db.scalars(select(ReadingImage.id).where(
                ReadingImage.reading_id==key).order_by(ReadingImage.id)))
        self.current_id = key
        started = perf_counter()
        result = None
        failure = Rejected("missing_photo","Снимок не найден")
        details = {"model":MODEL_ID}
        for image_id in images:
            try:
                if dial:
                    raise Rejected("calibration","Стрелочная шкала требует калибровки")
                with Session(self.engine) as db:
                    content = db.scalar(select(ReadingImage.content).where(ReadingImage.id==image_id))
                if self.net is None:
                    self.net = self.factory()
                result = recognize(self.net, content, *config, roi=json.loads(region) if region else None)
                details.update(box=result.box,warnings=result.warnings,photo_id=str(image_id),model=result.model)
                break
            except Rejected as error:
                failure = error
            except FileNotFoundError:
                failure = Rejected("weights_missing","Не установлены веса OCR")
                break
            except Exception:
                log.exception("Ошибка модели для задания %s",key)
                failure = Rejected("engine","Ошибка движка распознавания")
        details["elapsed_ms"] = round((perf_counter()-started)*1000)
        with Session(self.engine) as db, db.begin():
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = db.get(Reading,key)
            if not row or row.status!="queued" or row.ocr_region!=region:
                self.current_id = None
                return True
            if result is None:
                row.status = "failed"
                row.error_code = failure.code
                details["message"] = str(failure)
            else:
                record_ocr(db,key,result.raw,result.value,result.confidence)
            row.ocr_details = json.dumps(details,ensure_ascii=False)
        self.current_id = None
        return True
