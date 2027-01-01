import csv
from io import StringIO
from unittest.mock import Mock
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from sqlalchemy import update
from app.contracts.anomalies import Event
from app.storage.models import Reading, LoginSession

API = "/api/v1/admin/"
RANGE = "?from=2026-03-02T00:00:00Z&to=2026-03-04T00:00:00Z"
POLICY = dict(min_seconds=72000, max_seconds=100800, growth_percent="50.50")


def populate(c, kind="water", serial="0001"):
    m = c.post(
        "/api/v1/meters",
        json=dict(
            serial=serial,
            location="<b>Место</b>",
            name="=1+1",
            kind=kind,
            digits=7,
            scale=2,
        ),
    ).json()
    for i, value in enumerate(("1.25", "2.30", "3.51"), 1):
        response = c.post(
            "/api/v1/meters/" + m["id"] + "/readings",
            json=dict(revision=i, taken_at=f"2026-03-0{i}T12:00:00Z", value=value),
        )
        assert response.status_code == 201
    return m["id"]


def test_summary_and_filters(client, clients, server):
    root = clients("root", True)
    mid = populate(client)
    populate(clients("second"), "electricity")
    with Session(server.state.engine) as db, db.begin():
        db.add(
            Reading(
                meter_id=int(mid),
                author_id=int(client.uid),
                editor_id=int(client.uid),
                taken_at=1772452800,
                status="failed",
                error_code="engine",
            )
        )
    data = root.get(API + "overview" + RANGE).json()
    t = data["totals"]
    assert t["users"] == 3 and t["active"] == 2
    assert t["confirmed"] == t["pending"] == t["manual"] == 4
    assert t["water"] == t["electricity"] == "2.26" and t["growth"] is None
    assert t["failures"] == t["attempts"] == 1
    assert data["series"][0]["water"] == "1.05"
    assert root.get(API + "anomalies").json()["available"] is False
    path = API + "readings" + RANGE
    rows = root.get(
        path + "&limit=1&owner_id=" + client.uid + "&q=МЕСТО&corrected=true"
    ).json()
    assert rows["items"][0]["consumption"] == "1.21" and rows["next_cursor"] == "1"
    assert not root.get(path + "&has_event=false").json()["items"]
    assert len(root.get(path + "&kind=electricity").json()["items"]) == 2
    url = API + "reports" + RANGE + "&view=summary&meter_id=" + mid
    r = root.get(url).json()
    assert r["totals"]["water"] == "2.26" and r["totals"]["electricity"] is None
    assert r["items"][0]["pending"] == 2
    file = root.get(url + "&format=csv")
    rows = list(
        csv.DictReader(StringIO(file.content.decode("utf-8-sig")), delimiter=";")
    )
    assert (
        len(rows) == 3
        and rows[0]["Вода, м³"] == "2.26"
        and rows[-1]["Прибор"] == "'=1+1"
    )
    assert rows[0]["Рост"] == "" and rows[0]["Замеры"] == "2"
    assert "taken_at" not in file.text


def test_scoped_policy_and_anomalies(client, clients, server):
    root = clients("root", True)
    mid = populate(client)
    populate(client, "electricity")
    port = Mock(return_value=(Event(2, "growth", "Контрольное событие"),))
    server.state.analyzer = port
    path = API + "policy"
    before = root.get(path + "?kind=water").json()["id"]
    payload = dict(**POLICY, revision=before, kind="water")
    assert root.put(path, json={**payload, "max_seconds": 2}).status_code == 422
    assert root.put(path, json=payload).status_code == 202
    assert root.put(path, json=payload).status_code == 409
    assert port.call_count == 1
    assert root.get(path + "?kind=electricity").json()["id"] == before
    assert root.get(path + "?kind=water").json()["pending"] == 0
    a = root.get(API + "anomalies?event=growth&meter_id=" + mid).json()
    assert a["growth"] == a["meters"] == 1 and a["items"][0]["value"] == "2.30"
    assert a["items"][0]["growth_percent"] == "50.50"
    assert len(root.get(API + "readings?has_event=true").json()["items"]) == 1
    assert (
        root.get(API + "reports?view=summary&kind=water").json()["totals"]["growth"]
        == 1
    )
    assert (
        root.get(API + "audit?action=policy.create").json()["items"][0]["details"][
            "before"
        ]["id"]
        == before
    )


def test_admin_security(clients, client, server):
    root = clients("root", True)
    guest = TestClient(server, base_url="https://testserver")
    for route in [
        "overview",
        "readings",
        "users",
        "audit",
        "anomalies",
        "reports",
        "policy",
    ]:
        assert guest.get(API + route).status_code == 401
        assert client.get(API + route).status_code == 403
    assert (
        root.put(API + "policy", headers={"X-CSRF-Token": ""}, json=POLICY).status_code
        == 403
    )
    assert (
        root.get(API + "audit?action=session.login&actor_id=" + root.uid).json()[
            "items"
        ][0]["details"]
        == {}
    )
    path = API + "users/" + client.uid
    assert root.patch(path, json={"revision": 1, "blocked": True}).status_code == 200
    assert root.patch(path, json={"revision": 1, "blocked": False}).status_code == 409
    assert client.get("/api/v1/sessions/current").status_code == 401
    with Session(server.state.engine) as db, db.begin():
        db.execute(update(LoginSession).values(expires_at=0))
    assert root.get(API + "overview").status_code == 401


def test_concurrent_access_changes(clients, client):
    from concurrent.futures import ThreadPoolExecutor

    admin1 = clients("admin1", True)
    admin2 = clients("admin2")
    url = API + "users/"
    assert admin1.patch(url + admin2.uid, json={"role": "admin"}).is_success
    login = admin2.post(
        "/api/v1/sessions", json={"login": "admin2", "password": "strong-pass123"}
    )
    admin2.headers["X-CSRF-Token"] = login.json()["csrf"]

    def change(root):
        return root.patch(
            url + client.uid, json={"blocked": True, "revision": 1}
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(change, [admin1, admin2])) == [200, 409]
