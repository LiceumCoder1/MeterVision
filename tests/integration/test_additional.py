import json
import cv2
import numpy as np
import pytest
from sqlalchemy.orm import Session
from app.contracts.anomalies import Event
from app.vision.worker import Worker
from app.vision.scales import calibrated, Rejected
from app.storage.models import BillingEvent
from ml.dial_benchmark import scene

STAMP = "2026-03-04T10:00:00Z"


@pytest.mark.parametrize(
    "positions,expected",
    [
        ([3.44], "3"),
        ([3.42, 4.2], "34"),
        ([9.97, 9.7], "99"),
        ([0.03, 0.3], "00"),
        ([9.99, 0.3], "00"),
    ],
)
def test_geometry(positions, expected):
    data, layout, _ = scene(positions, offset=15)
    assert calibrated(None, data, len(expected), 0, "", layout).value == expected


def test_uncertain():
    for positions in [[1.0], [3.3, 8.5]]:
        data, layout, _ = scene(positions)
        with pytest.raises(Rejected):
            calibrated(None, data, len(positions), 0, "", layout)
    with pytest.raises(Rejected):
        calibrated(
            None,
            cv2.imencode(".png", np.zeros((160, 320, 3), np.uint8))[1].tobytes(),
            2,
            0,
            "",
            layout,
        )


def test_queue_calibration(client, server, clients):
    mid = client.post(
        "/api/v1/meters",
        json=dict(
            kind="water", location="А", serial="000001", digits=1, mechanism="dial"
        ),
    ).json()["id"]
    url = "/api/v1/meters/" + mid
    data, layout, _ = scene([4.3])
    files = [
        ("files", ("a.png", f, "image/png")) for f in (data, b"broken", scene([4.4])[0])
    ]
    resp = client.post(
        url + "/photos", data={"group": "true", "taken_at": STAMP}, files=files
    ).json()["items"]
    assert resp[0]["reading_id"] == resp[2]["reading_id"] and "error" in resp[1]
    pid = resp[0]["photo_id"]
    path = "/api/v1/photos/" + pid
    assert Worker(server.state.engine).process_one()
    assert client.get(path).json()["error_code"] == "calibration"
    body = dict(
        photo_id=pid, revision=1, layout=layout.model_dump(exclude={"reference_id"})
    )
    assert clients("other").put(url + "/calibration", json=body).status_code == 404
    body["layout"]["faces"][0]["x"] = 20
    assert client.put(url + "/calibration", json=body).status_code == 422
    body["layout"] = layout.model_dump(exclude={"reference_id"})
    assert client.put(url + "/calibration", json=body).status_code == 200
    assert client.put(url + "/calibration", json=body).status_code == 409
    assert client.get(url + "/calibration").json()["layout"] == layout.model_dump(
        exclude={"reference_id"}
    )
    retry = client.post(
        path + "/retry", json=dict(x=0, y=0, width=160, height=160)
    ).json()
    server.state.engine.dispose()
    assert Worker(server.state.engine).process_one()
    assert client.get("/api/v1/photos/" + retry["photo_id"]).json()["candidate"] == "4"
    saved = client.post(
        url + "/readings",
        json=dict(photo_id=retry["photo_id"], revision=2, value="5", taken_at=STAMP),
    ).json()
    assert len(saved["photo_ids"]) == 2
    assert saved["corrected"] and saved["raw_text"] == "4"


def test_lifecycle(server, clients, client, meter):
    admin = clients("root", True)
    url = "/api/v1/notifications"
    assert not client.get(url).json()["available"]
    server.state.analyzer = lambda history, policy: (
        Event(history[0].reading_id, "growth", "Проверить"),
    )
    r = client.post(
        meter + "/readings", json=dict(value="1", taken_at=STAMP, revision=1)
    ).json()

    def policy():
        assert (
            admin.put(
                "/api/v1/admin/policy",
                json=dict(growth_percent="50", min_seconds=1, max_seconds=180),
            ).status_code
            == 202
        )

    policy()
    notices = client.get(url + "?read=false").json()["items"]
    assert len(notices) == 1 and notices[0]["reading_id"] == r["id"]
    assert admin.patch(url + "/" + notices[0]["id"]).status_code == 404
    assert client.patch(url + "/read-all").status_code == 204
    policy()
    assert not client.get(url + "?read=false").json()["items"]
    assert len(client.get(url + "?read=true").json()["items"]) == 1
    server.state.analyzer = lambda *_: ()
    policy()
    assert not client.get(url + "?active=true").json()["items"]
    assert len(client.get(url + "?active=false").json()["items"]) == 1
    assert not client.get("/api/v1/activity").json()["unread"]


def test_outbox(client, clients, server, meter):
    admin = clients("root", True)
    url = "/api/v1/admin/integrations"
    assert (
        client.get(url).status_code
        == client.get("/admin/integrations").status_code
        == 403
    )
    r = client.post(
        meter + "/readings", json=dict(value="1.02", taken_at=STAMP, revision=1)
    ).json()
    assert client.patch(
        meter + "/readings/" + r["id"], json=dict(value="1.05", revision=2)
    ).is_success
    with Session(server.state.engine) as db, db.begin():
        job = db.get(BillingEvent, 1)
        assert json.loads(job.payload)["value"] == "1.02"
        job.status = "failed"
    assert client.patch(url + "/1").status_code == 403
    assert admin.patch(url + "/1").status_code == 204
    assert admin.patch(url + "/1").status_code == 409
    assert admin.get(url).json()["counts"] == {"pending": 2}


def test_perspective_registration():
    from app.vision.scales import align

    rng = np.random.default_rng(426)
    reference = np.full((480, 640, 3), 240, np.uint8)
    for x, y, r in rng.integers([0, 0, 3], [640, 480, 12], (350, 3)):
        cv2.circle(reference, (int(x), int(y)), int(r), (40, 60, 55), -1)
    matrix = cv2.getPerspectiveTransform(
        np.float32([[0, 0], [640, 0], [640, 480], [0, 480]]),
        np.float32([[30, 18], [628, 9], [635, 457], [15, 470]]),
    )
    photo = cv2.warpPerspective(reference, matrix, (640, 480))
    result = align(photo, reference)
    assert result is not None
    assert (
        cv2.absdiff(result, reference).mean()
        < cv2.absdiff(photo, reference).mean() * 0.35
    )
