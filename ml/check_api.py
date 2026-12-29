"""Сквозная проверка от multipart до record_ocr, без ручного запуска очереди."""
import json
import tempfile
import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.main import create_app
from ml.real import ROOT


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"worker.sqlite"
        cfg=Config("alembic.ini")
        cfg.attributes["db"]=path
        command.upgrade(cfg,"head")
        with TestClient(create_app(path),base_url="http://127.0.0.1:8000/api/v1/") as c:
            credentials=dict(login="fixture",password="local-test-1234")
            c.post("users",json=credentials).raise_for_status()
            c.headers["X-CSRF-Token"]=c.post("sessions",json=credentials).json()["csrf"]
            def wait(photo_id):
                for _ in range(240):
                    reply=c.get(f"photos/{photo_id}").json()
                    if reply["status"]!="queued":
                        return reply
                    time.sleep(.1)
                raise TimeoutError("Не завершилась очередь")
            rows=json.loads((ROOT/"wheels.json").read_text())
            for row in [next(r for r in rows if r["path"]=="zapadee-0045.jpg"),
                        next(r for r in rows if r["kind"]=="electricity")]:
                meter=c.post("meters",json=dict(serial="test",kind=row["kind"],location="lab",
                             digits=len(row["expected"]),scale=row["scale"])).json()
                stamp="2026-01-01T10:00:00Z"
                photo=c.post(f"meters/{meter['id']}/photos",data={"taken_at":stamp},
                             files={"files":(row["path"],(ROOT/row["path"]).read_bytes())}).json()["items"][0]
                first=wait(photo["photo_id"])
                print("full",row["group"],first["status"],first["candidate"])
                assert first["status"]=="ready" and first["raw_text"]==row["expected"]
                x,y,w,h=row["box"]
                second=c.post(f"photos/{photo['photo_id']}/retry",
                              json=dict(x=x,y=y,width=w,height=h)).json()
                result=wait(second["photo_id"])
                print("roi",row["group"],result)
                assert result["status"]=="ready" and result["raw_text"]==row["expected"]
                saved=c.post(f"meters/{meter['id']}/readings",
                    json=dict(photo_id=second["photo_id"],taken_at=stamp,revision=1,value=result["candidate"]))
                saved.raise_for_status()
                assert not saved.json()["corrected"] and saved.json()["raw_text"]==row["expected"]


if __name__=="__main__":
    main()
