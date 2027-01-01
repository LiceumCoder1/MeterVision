from fastapi.testclient import TestClient
from billing.main import create_app


def test_receiver(tmp_path, monkeypatch):
    monkeypatch.setenv("MB_VIEW_PASSWORD", "viewer")
    monkeypatch.setenv("MB_WATER_RATE", "45")
    key = "a" * 32
    app = create_app(tmp_path / "events.db", key)
    with TestClient(app) as c:
        url = "/api/v1/readings"
        event = dict(
            event_id="one",
            source="Test",
            reading_id="1",
            revision=1,
            meter_id="8",
            serial="<script>",
            resource="water",
            unit="m3",
            value="100.00",
            taken_at="2026-03-01T10:00:00+03:00",
            sent_at="2026-03-05T00:00:00Z",
        )
        assert c.get("/health").status_code == 200
        assert c.get("/").status_code == 401
        assert (
            c.post(
                url, json=event, headers={"Authorization": "Bearer wrong"}
            ).status_code
            == 401
        )

        def post(**changes):
            return c.post(
                url,
                json={**event, **changes},
                headers={"Authorization": "Bearer " + key},
            )

        def summary():
            return c.get("/api/v1/summary", auth=("demo", "viewer")).json()

        assert post(value=100.1).status_code == 422
        assert post(unit="kWh").status_code == 422
        assert post().json()["status"] == "accepted"
        assert summary()["meters"][0]["charge"] is None
        assert post().json()["status"] == "duplicate"
        assert post(value="101").status_code == 409
        assert post(event_id="other").status_code == 409
        assert post(
            event_id="later",
            reading_id="3",
            value="110.15",
            taken_at="2026-03-03T00:00:00Z",
        ).is_success
        assert post(event_id="corrected", revision=2, value="102").is_success
        assert summary()["meters"][0]["consumption"] == "8.15"
        assert post(
            event_id="back",
            reading_id="2",
            revision=3,
            value="107.15",
            taken_at="2026-03-02T00:00:00Z",
        ).is_success
        assert post(
            event_id="old",
            reading_id="2",
            revision=1,
            value="104",
            taken_at="2026-03-02T00:00:00Z",
        ).is_success
        s = summary()
        assert s["measurements"] == 3 and s["events"] == 5
        assert s["meters"][0]["charge"] == "135.00"
        assert "<script>" not in c.get("/", auth=("demo", "viewer")).text
