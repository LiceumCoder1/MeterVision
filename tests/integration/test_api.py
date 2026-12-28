from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pytest
from PIL import Image
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.history import record_ocr
from app.storage.models import BillingEvent, Reading, User

API = "/api/v1"
CREDS = dict(login="anna", password="strong-pass123")
BASE = dict(kind="water", location="Ванная", serial="003", integer_digits=5, scale=2)
T = "2026-04-02T12:00:00+00:00"


def test_registration(client, server):
    with Session(server.state.engine) as db:
        assert db.get(User, int(client.uid)).password_hash.startswith("$argon2id$")
    assert (
        client.post(API + "/users", json={**CREDS, "login": "ANNA"}).status_code == 409
    )
    assert (
        client.post(API + "/users", json={**CREDS, "role": "admin"}).status_code == 422
    )
    assert (
        client.post(API + "/users", json={**CREDS, "invite": "a" * 32}).status_code
        == 403
    )
    assert (
        client.post(
            API + "/sessions", json={**CREDS, "password": "wrong123456"}
        ).status_code
        == 401
    )
    assert client.get(API + "/sessions/current").json()["role"] == "user"
    assert client.get(API + "/admin/users").status_code == 403
    assert (
        client.patch(
            API + "/admin/users/" + client.uid, json={"role": "admin"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            API + "/meters", json=BASE, headers={"Origin": "https://other.invalid"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            API + "/meters", json=BASE, headers={"X-CSRF-Token": "wrong"}
        ).status_code
        == 403
    )
    assert client.delete(API + "/sessions/current").status_code == 204
    assert client.get(API + "/meters").status_code == 401


def test_access_and_audit(client, clients, server, meter):
    root = clients("root", True)
    path = API + "/admin/users/"
    assert (
        root.post(
            API + "/users",
            json={**CREDS, "login": "bob", "invite": server.state.invite},
        ).status_code
        == 403
    )
    for change in [{"blocked": True}, {"role": "user"}]:
        assert root.patch(path + root.uid, json=change).status_code == 409
    assert root.patch(path + client.uid, json={"blocked": True}).status_code == 200
    assert client.get(meter).status_code == 401
    assert client.post(API + "/sessions", json=CREDS).status_code == 403
    assert (
        root.patch(
            path + client.uid, json={"blocked": False, "role": "admin"}
        ).status_code
        == 200
    )
    assert client.post(API + "/sessions", json=CREDS).json()["role"] == "admin"
    assert client.get(API + "/admin/users?q=ANN").json()["items"][0]["id"] == client.uid
    assert root.patch(path + client.uid, json={"role": "user"}).status_code == 200
    assert client.get(API + "/admin/users").status_code == 401
    logs = root.get(API + "/admin/audit?action=user.access").json()["items"]
    assert len(logs) == 3 and logs[0]["details"]["before"]["role"] == "admin"
    assert "password" not in str(logs)


def test_ownership(client, clients, meter):
    other = clients("ivan")
    assert other.get(meter).status_code == 404
    assert other.get(meter + "/readings").status_code == 404
    assert other.get(meter + "/export?format=csv").status_code == 404
    assert other.patch(meter, json={"revision": 1, "name": "X"}).status_code == 404
    assert other.delete(meter, headers={"If-Match": "1"}).status_code == 404
    assert other.get(API + "/meters").json()["items"] == []
    assert (
        other.post(API + "/meters", json={**BASE, "owner_id": client.uid}).status_code
        == 403
    )
    root = clients("root", True)
    assert root.patch(meter, json={"revision": 1, "name": "Узел"}).status_code == 200
    assert client.get(meter).json()["name"] == "Узел"
    assert (
        root.post(API + "/meters", json={**BASE, "owner_id": client.uid}).status_code
        == 201
    )
    assert (
        root.post(
            meter + "/readings", json=dict(taken_at=T, value="1", revision=2)
        ).status_code
        == 404
    )
    assert root.delete(meter, headers={"If-Match": "2"}).status_code == 204


def test_meters(client, meter):
    path = API + "/meters"
    assert client.post(path, json=BASE).status_code == 201
    assert client.post(path, json=BASE).status_code == 409
    assert (
        client.get(path, params={"q": "кухНЯ"}).json()["items"][0]["serial"] == "0001"
    )
    for extra in [
        {"digits": 1},
        {"scale": 14},
        {"name": " "},
        {"unit": "кВт·ч"},
        {"integer_digits": True},
    ]:
        assert client.post(path, json={**BASE, **extra}).status_code == 422
    page = client.get(path + "?limit=1&sort=serial&direction=desc").json()
    assert page["next_cursor"] == "1" and page["items"][0]["serial"] == "003"
    assert (
        client.get(path + "?cursor=1&limit=1&sort=serial&direction=desc").json()[
            "next_cursor"
        ]
        is None
    )
    assert (
        client.patch(meter, json={"revision": 1, "owner_id": "99"}).status_code == 422
    )
    assert (
        client.patch(meter, json={"revision": 1, "status": "inactive"}).status_code
        == 200
    )
    assert client.get(path + "?status=inactive").json()["items"][0]["name"] == "0001"
    assert client.delete(meter, headers={"If-Match": "1"}).status_code == 409


def reading(client, meter, revision, day, value):
    return client.post(
        meter + "/readings",
        json=dict(
            revision=revision, taken_at=T.replace("02T", f"{day:02}T"), value=value
        ),
    )


def test_history(client, meter):
    assert reading(client, meter, 1, 1, "10.01").status_code == 201
    assert reading(client, meter, 2, 3, "10.03").status_code == 201
    assert reading(client, meter, 3, 2, "10.04").status_code == 422
    assert reading(client, meter, 3, 2, "10.00").status_code == 422
    assert reading(client, meter, 3, 2, "10.02").status_code == 201
    assert reading(client, meter, 4, 2, "10.02").status_code == 409
    history = meter + "/readings"
    rows = client.get(history).json()["items"]
    assert [r["consumption"] for r in rows] == [None, "0.01", "0.01"]
    assert (
        client.get(history, params={"from": T, "limit": 1}).json()["items"] == rows[1:2]
    )
    assert client.get(history + "?direction=desc&limit=1").json()["items"] == rows[2:]
    assert client.patch(meter, json={"revision": 4, "digits": 8}).status_code == 409
    assert client.delete(meter, headers={"If-Match": '"4"'}).status_code == 204
    assert client.get(API + "/meters").json()["items"] == []
    assert len(client.get(history).json()["items"]) == 3
    assert reading(client, meter, 5, 4, "10.04").status_code == 409
    assert (
        client.post(API + "/meters", json={**BASE, "serial": "0001"}).status_code == 201
    )


@pytest.mark.parametrize("value", [1.1, "-1", "1e3", "123456.00", "0.001", "NaN"])
def test_precision(client, meter, value):
    assert reading(client, meter, 1, 1, value).status_code == 422


def png(color):
    data = BytesIO()
    Image.new("RGB", (3, 3), color).save(data, "PNG")
    return ("files", ("test.png", data.getvalue(), "image/png"))


def test_photo_correction(client, clients, server, meter):
    other = clients("other")
    files = [png("blue"), png("red")]
    data = {"group": "true", "taken_at": T}
    result = client.post(meter + "/photos", files=files, data=data)
    assert result.status_code == 202, result.text
    items = result.json()["items"]
    assert items[0]["reading_id"] == items[1]["reading_id"]
    assert client.post(meter + "/photos", files=files[:1], data=data).status_code == 409
    assert (
        client.post(
            meter + "/photos", files={"files": ("x", b"bad")}, data=data
        ).status_code
        == 415
    )
    photo = API + "/photos/" + items[0]["photo_id"]
    assert (
        other.get(photo).status_code == other.get(photo + "/content").status_code == 404
    )
    assert client.get(photo + "/content").content == files[0][1][1]
    path = meter + "/readings"
    add = dict(revision=1, taken_at=T, value="12.31", photo_id=items[0]["photo_id"])
    assert client.post(path, json=add).status_code == 409
    with Session(server.state.engine) as db, db.begin():
        record_ocr(db, int(items[0]["reading_id"]), "00012.30", "12.30", "0.985")
    assert client.get(photo).json()["confidence"] == "0.985000"
    res = client.post(path, json=add)
    assert res.status_code == 201, res.text
    assert res.json()["corrected"] and len(res.json()["photo_ids"]) == 2
    assert client.post(path, json=add).status_code == 200
    update = path + "/" + res.json()["id"]
    assert (
        other.patch(update, json={"revision": 2, "value": "12.50"}).status_code == 404
    )
    assert (
        client.patch(
            update, json={"revision": 2, "value": "12.50", "raw_text": "x"}
        ).status_code
        == 422
    )
    assert (
        client.patch(update, json={"revision": 2, "value": "12.50"}).status_code == 200
    )
    r = client.get(path).json()["items"][0]
    assert (r["value"], r["candidate"], r["raw_text"]) == ("12.50", "12.30", "00012.30")
    with Session(server.state.engine) as db, pytest.raises(IntegrityError):
        db.execute(text("UPDATE readings SET ocr_units=0"))


def test_atomic_failure_and_ports(server, client, meter, clients):
    from unittest.mock import Mock

    from app.contracts.anomalies import Event

    assert client.get(meter + "/export?format=xlsx").status_code == 503
    assert client.get("/meters").status_code == 503
    server.state.analyzer = Mock(side_effect=RuntimeError())
    assert reading(client, meter, 1, 1, "1").status_code == 503
    assert client.get(meter).json()["revision"] == 1
    with Session(server.state.engine) as db:
        for cls in [Reading, BillingEvent]:
            assert db.scalar(select(func.count()).select_from(cls)) == 0
    server.state.analyzer = Mock(return_value=(Event(1, "interval", "Тест порта"),))
    assert reading(client, meter, 1, 1, "1").json()["events"][0]["kind"] == "interval"
    assert (
        client.get(API + "/notifications").json()["items"][0]["message"] == "Тест порта"
    )
    root = clients("root", True)
    assert root.get(API + "/notifications").json()["items"] == []
    assert root.get(API + "/admin/reports").json()["items"][0]["interval"] == 1
    assert root.get(API + "/admin/reports?format=csv").status_code == 200
    assert (
        root.put(
            API + "/admin/policy",
            json=dict(growth_percent="25.50", min_seconds=0, max_seconds=1),
        ).status_code
        == 202
    )
    assert root.get(API + "/admin/policy").json()["growth_percent"] == "25.50"


def test_concurrent_duplicate(client, meter):
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: reading(client, meter, 1, 1, "1.00").status_code, range(2)
            )
        )
    assert sorted(results) == [201, 409]


def test_invalid_batch_and_partial_acceptance(client, meter):
    response = client.post(
        meter + "/photos",
        files=[png("blue"), ("files", ("bad.jpg", b"bad", "image/jpeg"))],
        data={"taken_at": [T, T]},
    )
    assert response.status_code == 202, response.text
    ok, bad = response.json()["items"]
    assert ok["status"] == "queued" and bad["status_code"] == 415
    assert client.get(meter + "/readings").json()["items"] == []


def test_correction_neighbors_and_audit(client, meter, clients):
    for i in [1, 2, 3]:
        assert reading(client, meter, i, i, str(i)).status_code == 201
    url = meter + "/readings/2"
    assert client.patch(url, json={"revision": 4, "value": "3.01"}).status_code == 422
    assert client.patch(url, json={"revision": 4, "value": "0"}).status_code == 422
    assert client.patch(url, json={"revision": 4, "value": "2.55"}).status_code == 200
    assert client.patch(url, json={"revision": 4, "value": "2.11"}).status_code == 409
    assert client.get(meter + "/readings").json()["items"][2]["consumption"] == "0.45"
    root = clients("root", True)
    items = root.get(API + "/admin/audit?action=reading.edit").json()["items"]
    assert len(items) == 1 and items[0]["details"]["before"] == "2.00"
    assert root.get(API + "/admin/reports").status_code == 202
