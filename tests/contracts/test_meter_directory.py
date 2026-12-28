"""Приёмка в Chromium с изолированным тестовым API."""
from pathlib import Path
import shutil
from urllib.parse import urlsplit
import pytest
from jinja2 import Environment, DictLoader, StrictUndefined
from playwright.sync_api import sync_playwright, expect

DIR = Path("generated/directory")
BASE = """<!doctype html><meta name="viewport" content="width=device-width">
{% block head %}{% endblock %}{% block content %}{% endblock %}{% block scripts %}{% endblock %}"""
METER = dict(id="7", owner_id="42", kind="water", serial="0012", location="<b>Кухня</b>",
             digits=6, scale=2, revision=3, archived_at=None)


@pytest.mark.parametrize("role", ["user", "admin"])
def test_crud(role):
    env = Environment(loader=DictLoader({"base.html": BASE, "index.html": (DIR/"index.html").read_text()}),
                      autoescape=True, undefined=StrictUndefined)
    html = env.get_template("index.html").render(viewer={"id": "42", "role": role},
                                                 csrf_token="token", api_base="/api/v1")
    changes, unknown, errors = [], [], []
    items = [METER.copy()]

    def respond(route):
        req = route.request
        path = urlsplit(req.url).path
        if not req.url.startswith("https://test.invalid/"):
            unknown.append(req.url)
            return route.abort()
        if path == "/meters":
            return route.fulfill(body=html, content_type="text/html")
        if path in ("/generated/directory/directory.css", "/generated/directory/directory.js"):
            return route.fulfill(path=DIR / Path(path).name)
        if path == "/api/v1/admin/users" and role == "admin":
            return route.fulfill(json={"items": [{"id": "42", "login": "tester"}], "next_cursor": None})
        if path == "/api/v1/meters" and req.method == "GET":
            return route.fulfill(json={"items": items, "next_cursor": None})
        if path in ("/api/v1/meters", "/api/v1/meters/7") and req.method in ("POST", "PATCH", "DELETE"):
            changes.append((req.method, path, req.headers, req.post_data_json if req.post_data else None))
            if req.method == "DELETE":
                items.clear()
                return route.fulfill(status=204)
            items[:] = [{**METER, **req.post_data_json}]
            return route.fulfill(status=201 if req.method == "POST" else 200, json=items[0])
        unknown.append(req.url)
        return route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 360, "height": 780})
        page.set_default_timeout(3000)
        page.route("**/*", respond)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("https://test.invalid/meters")
        ui = page.get_by_test_id
        expect(ui("row-7")).to_contain_text("0012")
        expect(ui("row-7")).to_contain_text("<b>Кухня</b>")
        expect(page.locator('a[href="/meters/7/history"]')).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= 360")
        ui("edit-7").click()
        page.locator('[name=location]').fill("Зал")
        ui("save").click()
        expect(ui("row-7")).to_contain_text("Зал")
        assert changes[0][3]["revision"] == 3 and changes[0][3]["location"] == "Зал"
        page.once("dialog", lambda dialog: dialog.dismiss())
        ui("delete-7").click()
        assert len(changes) == 1
        page.once("dialog", lambda dialog: dialog.accept())
        ui("delete-7").click()
        expect(ui("empty")).to_be_visible()
        assert changes[1][2]["if-match"].strip('"') == "3"
        ui("add").click()
        if role == "admin":
            page.locator("[name=owner_id]").select_option("42")
        page.locator("[name=kind]").select_option("electricity")
        for key, value in dict(serial="0008", location="Дом", digits="6", scale="1").items():
            page.locator(f"[name={key}]").fill(value)
        ui("save").click()
        expect(ui("row-7")).to_contain_text("0008")
        assert [(verb, path) for verb, path, *_ in changes] == [
            ("PATCH", "/api/v1/meters/7"), ("DELETE", "/api/v1/meters/7"), ("POST", "/api/v1/meters")]
        assert all(headers.get("x-csrf-token") == "token" for _, _, headers, _ in changes)
        body = changes[-1][3]
        assert body["digits"] == 6 and body["scale"] == 1 and body["kind"] == "electricity"
        assert body.get("owner_id") == ("42" if role == "admin" else None)
        assert not unknown and not errors
        browser.close()
