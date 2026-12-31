from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.storage.models import Notification


def test_private_pages_and_activity(server, client, clients, meter):
    with TestClient(server, base_url="https://testserver") as guest:
        assert guest.get("/").url.path == "/login"
        assert guest.get("/api/v1/activity").status_code == 401
    assert client.get("/admin").status_code == 403
    assert clients("root", True).get("/admin").status_code == 200
    other = clients("other")
    url = meter.removeprefix("/api/v1") + "/history"
    assert other.get(url).status_code == 404
    assert client.get(url).status_code == 200
    reading = client.post(
        meter + "/readings",
        json={"revision": 1, "taken_at": "2026-03-03T08:00:00Z", "value": "9.00"},
    ).json()
    with Session(server.state.engine) as db, db.begin():
        db.add(
            Notification(
                user_id=int(client.uid),
                reading_id=int(reading["id"]),
                message="Тест уведомления",
            )
        )
    assert other.get("/api/v1/activity").json() == {
        "actions": [],
        "queued": 0,
        "unread": 0,
    }
    activity = client.get("/api/v1/activity").json()
    assert (
        activity["unread"] == 1
        and activity["actions"][0]["action"] == "reading.confirm"
    )
    notification = client.get("/api/v1/notifications").json()["items"][0]
    assert notification["meter_id"] == reading["meter_id"]
    path = "/api/v1/notifications/" + notification["id"]
    assert other.patch(path).status_code == 404
    assert client.patch(path).status_code == 204
    assert client.get("/api/v1/activity").json()["unread"] == 0
