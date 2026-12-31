"""Живой FastAPI и Chromium. Для полного прогона требуется MV_REAL_OCR=1."""

import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Thread

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from app.main import create_app

SIZES = [(1366, 768), (360, 800), (390, 844), (768, 1024), (1920, 1080)]
SHOTS = Path("runtime/screens")
REAL = os.environ.get("MV_REAL_OCR") == "1"
PHOTO = Path("runtime/evaluation/zapadee-0045.jpg")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    path = tmp_path_factory.mktemp("site") / "test.db"
    env = dict(os.environ, MV_DB=str(path))
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
    )
    invite = subprocess.check_output(
        [sys.executable, "-m", "app.manage", "invite"], env=env, text=True
    ).strip()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        app = create_app(path, origin=url)
        service = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        for _ in range(100):
            if service.started:
                break
            time.sleep(0.05)
        assert service.started
        try:
            yield url, invite
        finally:
            service.should_exit = True
            thread.join(10)


def snap(p, name):
    p.evaluate("document.fonts.ready")
    p.wait_for_timeout(200)
    assert p.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
    width = p.viewport_size["width"]
    if width in [1366, 390]:
        SHOTS.mkdir(parents=True, exist_ok=True)
        p.screenshot(path=SHOTS / f"{name}-{width}.png", full_page=True)


def fill(p, user="Иван"):
    p.fill("[name=login]", user)
    p.fill("[name=password]", "temporary-test-1234")
    p.click("form .primary")
    p.wait_for_url("/")


def seed(p):
    def post(path, body):
        res = p.request.post(
            "/api/v1/" + path, data=body, headers={"X-CSRF-Token": csrf}
        )
        assert res.ok, res.text()
        return res.json()

    csrf = next(c["value"] for c in p.context.cookies() if c["name"] == "mv_csrf")
    for j, (name, resource) in enumerate(
        [
            ("Холодная вода", "water"),
            ("Электросчётчик", "electricity"),
            ("Горячая вода", "water"),
        ]
    ):
        meter = post(
            "meters",
            {
                "kind": resource,
                "location": "Кухня",
                "name": name,
                "serial": f"00{421865 + j}",
                "digits": 5,
                "scale": 0,
            },
        )
        value = [740, 14320, 412][j]
        for i in range(12):
            stamp = (datetime.now(UTC) - timedelta(days=24 - 2 * i)).replace(
                microsecond=0
            )
            value += [3, 6, 5, 7, 4, 8, 7, 10, 6, 8, 5, 9][(i + j * 4) % 12] * (j + 1)
            meter = post(
                f"meters/{j + 1}/readings",
                {
                    "revision": meter["revision"],
                    "value": str(value),
                    "taken_at": stamp.isoformat(),
                },
            )


def test_flow(server):
    url, invite = server
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        p = browser.new_page(base_url=url, locale="ru-RU", has_touch=True)
        errors = []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.set_default_timeout(10000)
        p.goto("/")
        expect(p).to_have_url(url + "/login")
        p.click(".auth a.center")
        fill(p)
        expect(p.locator("nav a[href='/admin']")).to_have_count(0)
        assert p.request.get("/admin").status == 403
        p.click("#exit")
        p.wait_for_url("/login")
        fill(p)
        seed(p)
        assert p.goto("/meters").status == 503
        expect(p.locator("main")).to_contain_text("ещё не установлен")
        for w, h in SIZES:
            p.set_viewport_size({"width": w, "height": h})
            p.goto("/login")
            snap(p, "login")
            p.goto("/")
            p.wait_for_selector("tbody tr")
            expect(p.locator(".metrics article")).to_have_count(4)
            assert (
                p.evaluate(
                    "Chart.getChart(document.querySelector('canvas')).data.datasets.length"
                )
                == 2
            )
            snap(p, "home")
            if w <= 768:
                p.tap("#menu")
                expect(p.locator("aside")).to_be_visible()
                p.tap("#shade", position={"x": w - 10, "y": 50})
            p.goto("/meters/1/history")
            p.wait_for_selector("tbody tr")
            snap(p, "history")
            p.fill("#search", "818")
            expect(p.locator("tbody tr")).to_have_count(1)
            p.fill("#search", "")
            p.click("#next")
            expect(p.locator("tbody tr")).to_have_count(2)
            for mode in ("daily", "value"):
                p.select_option("#mode", mode)
                assert p.evaluate("!!Chart.getChart(document.querySelector('canvas'))")
            p.click("[data-format=csv]")
            expect(p.locator("#notice")).to_contain_text("не установлен")
            p.goto("/notifications")
            expect(p.locator("#feed")).to_contain_text("нет")
            snap(p, "notifications")
            p.goto("/capture")
            p.select_option("#meter", "1")
            p.set_input_files("#files", str(PHOTO))
            snap(p, "capture")
        p.set_viewport_size({"width": 390, "height": 844})
        p.evaluate(
            "() => { navigator.mediaDevices.getUserMedia=async()=>{throw new Error('denied')} }"
        )
        p.click("#camera")
        expect(p.locator("#notice")).to_contain_text("галереи")
        p.set_input_files(
            "#files",
            {"name": "bad.png", "mimeType": "image/png", "buffer": b"not a photo"},
        )
        p.evaluate("""window.loadingSeen=false
          new MutationObserver(()=>{if(document.querySelector('#results .loading')) window.loadingSeen=true})
          .observe(document.querySelector('#results'),{childList:true,subtree:true})""")
        p.click("#send")
        expect(p.locator(".preview")).to_have_count(1)
        expect(p.locator(".preview")).to_contain_text("JPEG")
        p.click(".preview button")
        p.wait_for_selector(".retry", timeout=30000)
        assert p.evaluate("window.loadingSeen")
        expect(p.locator("#results")).to_contain_text("Предыдущее · 818")
        if REAL:
            expect(p.locator(".raw")).to_have_text("00980")
        for w, h in SIZES:
            p.set_viewport_size({"width": w, "height": h})
            snap(p, "result")
        p.set_viewport_size({"width": 390, "height": 844})
        p.wait_for_function("document.querySelector('.clear').onclick !== null")
        p.click(".clear")
        img = p.locator(".frame img")
        img.scroll_into_view_if_needed()
        box = img.bounding_box()
        nw, nh = img.evaluate("im=>[im.naturalWidth,im.naturalHeight]")

        def pt(x, y):
            return {
                "x": box["x"] + x * box["width"] / nw,
                "y": box["y"] + y * box["height"] / nh,
            }

        cdp = p.context.new_cdp_session(p)
        for action, coords in [
            ("touchStart", [pt(66, 18)]),
            ("touchMove", [pt(505, 136)]),
            ("touchEnd", []),
        ]:
            cdp.send(
                "Input.dispatchTouchEvent", {"type": action, "touchPoints": coords}
            )
        expect(p.locator(".rect")).to_be_visible()
        p.set_viewport_size({"width": 1366, "height": 768})
        with p.expect_response("**/photos/*/retry") as result:
            p.click(".retry")
        assert result.value.status == 202, result.value.text()
        coords = result.value.request.post_data_json
        assert all(
            abs(coords[k] - v) <= 2
            for k, v in {"x": 66, "y": 18, "width": 439, "height": 118}.items()
        )
        p.wait_for_selector(".confirm", timeout=30000)
        if REAL:
            expect(p.locator(".raw")).to_have_text("00980")
        expect(p.locator(".previous")).to_contain_text("818")
        p.fill("[name=value]", "12.5")
        p.click(".confirm")
        expect(p.locator("#results .error")).to_contain_text("после")
        p.fill("[name=value]", "1")
        p.click(".confirm")
        expect(p.locator("#results .error")).to_contain_text("соседних")
        p.fill("[name=value]", "981")
        expect(p.locator(".delta")).to_contain_text("163 м³")
        p.click(".confirm")
        p.click("#results a")
        p.click("tbody tr:first-child button")
        expect(p.locator("dialog")).to_contain_text("Ручная правка · Да")
        expect(p.locator("dialog img")).to_be_visible()
        if REAL:
            expect(p.locator("dialog")).to_contain_text("00980")
        p.fill("dialog input[name=value]", "982")
        p.click("dialog form button")
        expect(p.locator("tbody tr").first).to_contain_text("982")
        p.goto("/profile")
        p.click("#logout")
        p.wait_for_url("/login")
        p.goto("/register")
        p.click("summary")
        p.fill("[name=invite]", invite)
        fill(p, "Администратор")
        expect(p.locator("nav a[href='/admin']")).to_be_visible()
        assert p.goto("/admin").ok
        browser.close()
        assert not errors, errors
