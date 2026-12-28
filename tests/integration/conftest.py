import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import create_app
from app.manage import issue_invite

API = "/api/v1"


@pytest.fixture
def server(tmp_path):
    path = tmp_path / "test.sqlite"
    config = Config("alembic.ini")
    config.attributes["db"] = path
    command.upgrade(config, "head")
    app = create_app(path, origin="https://testserver")
    with Session(app.state.engine) as db, db.begin():
        app.state.invite = issue_invite(db)
    yield app
    app.state.engine.dispose()


@pytest.fixture
def clients(server):
    opened = []

    def create(login="anna", admin=False):
        client = TestClient(server, base_url="https://testserver")
        opened.append(client)
        creds = dict(login=login, password="strong-pass123")
        result = client.post(
            API + "/users",
            json={**creds, **({"invite": server.state.invite} if admin else {})},
        )
        assert result.status_code == 201, result.text
        session = client.post(API + "/sessions", json=creds)
        assert session.status_code == 200, session.text
        client.headers["X-CSRF-Token"] = session.json()["csrf"]
        client.uid = result.json()["id"]
        return client

    yield create
    for c in opened:
        c.close()


@pytest.fixture
def client(clients):
    return clients()


@pytest.fixture
def meter(client):
    result = client.post(
        API + "/meters",
        json=dict(kind="water", serial="0001", location="Кухня", digits=7, scale=2),
    )
    assert result.status_code == 201, result.text
    return API + "/meters/" + result.json()["id"]
