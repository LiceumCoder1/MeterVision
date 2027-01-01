"""Локальный замер административных выборок на временной синтетической базе."""

import resource
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import create_app
from app.manage import issue_invite
from app.storage.models import Meter


def main():
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "admin.sqlite"
        cfg = Config("alembic.ini")
        cfg.attributes["db"] = path
        command.upgrade(cfg, "head")
        app = create_app(path)
        with Session(app.state.engine) as db, db.begin():
            invite = issue_invite(db)
        client = TestClient(app)
        credentials = {"login": "benchmark", "password": "benchmark-local"}
        client.post(
            "/api/v1/users", json={**credentials, "invite": invite}
        ).raise_for_status()
        client.post("/api/v1/sessions", json=credentials).raise_for_status()
        with Session(app.state.engine) as db, db.begin():
            for i in range(100):
                db.add(
                    Meter(
                        owner_id=1,
                        name="Тест",
                        location="Тест",
                        serial=str(i),
                        integer_digits=7,
                        scale=2,
                        mechanism="roller",
                        kind="water" if i % 2 else "electricity",
                        unit="м³" if i % 2 else "кВт·ч",
                    )
                )
            db.flush()
            db.connection().exec_driver_sql("""WITH RECURSIVE seq(n) AS
                (VALUES(0) UNION ALL SELECT n+1 FROM seq WHERE n<999)
                INSERT INTO readings(meter_id,taken_at,value_units,corrected,author_id,editor_id,status,confirmed_at,created_at)
                SELECT meters.id,1700000000+86400*n,n,1,1,1,'confirmed',1700000000+86400*n,1700000000+86400*n
                FROM meters CROSS JOIN seq""")
        for route in ["overview", "readings?limit=15", "reports?view=summary&limit=15"]:
            times = []
            for _ in range(3):
                start = perf_counter()
                response = client.get("/api/v1/admin/" + route)
                times.append(perf_counter() - start)
                response.raise_for_status()
                result = response.json()
                if "totals" in result:
                    assert result["totals"]["confirmed"] == 100000
                    assert (
                        result["totals"]["water"]
                        == result["totals"]["electricity"]
                        == "499.50"
                    )
                if "items" in result:
                    assert len(result["items"]) == 15
            print(
                route, round(median(times) * 1000), "мс", len(response.content), "байт"
            )
        print(
            "Пик RSS процесса",
            round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
            "МиБ",
        )
        client.close()
        app.state.engine.dispose()


if __name__ == "__main__":
    main()
