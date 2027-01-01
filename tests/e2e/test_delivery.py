"""Два реальных Uvicorn, разрыв соединения, перезапуск, повтор и кадры Chromium."""

import os
import secrets
import shutil
import socket
import subprocess
import sys
import time
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from ml.dial_benchmark import scene


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait(check):
    for _ in range(160):
        if check():
            return
        time.sleep(0.15)
    raise AssertionError("Ожидание результата истекло")


def test_delivery(tmp_path):
    a, b = port(), port()
    base = f"http://127.0.0.1:{a}"
    remote = f"http://127.0.0.1:{b}"
    secret = secrets.token_hex(32)
    password = secrets.token_hex(12)
    env = dict(
        os.environ,
        MV_ORIGIN=base,
        MV_DB=str(tmp_path / "mv.db"),
        MV_BILLING_SECRET=secret,
        MV_BILLING_URL=remote,
        MB_DB=str(tmp_path / "mb.db"),
        MB_SECRET=secret,
        MB_VIEW_PASSWORD=password,
    )
    cmd = [sys.executable, "-m"]
    subprocess.run(cmd + ["alembic", "upgrade", "head"], env=env, check=True)
    invite = subprocess.check_output(
        cmd + ["app.manage", "invite"], env=env, text=True
    ).strip()
    processes = {}
    phase = "idle"
    peak = {}
    stop = threading.Event()

    def sample():
        while not stop.wait(0.03):
            if len(processes) != 2:
                continue
            try:
                rss = sum(
                    int(
                        Path(f"/proc/{p.pid}/status")
                        .read_text()
                        .split("VmRSS:")[1]
                        .split()[0]
                    )
                    for p in list(processes.values())
                )
                peak[phase] = max(peak.get(phase, 0), round(rss / 1024, 1))
            except (OSError, IndexError):
                pass

    thread = threading.Thread(target=sample, daemon=True)
    thread.start()

    def halt(n):
        p = processes.pop(n)
        p.terminate()
        p.wait(timeout=15)

    def launch(n):
        module = "app" if n == a else "billing"
        processes[n] = subprocess.Popen(
            cmd
            + [
                "uvicorn",
                module + ".main:app",
                "--port",
                str(n),
                "--log-level",
                "warning",
            ],
            env=env,
        )

        cpus = sorted(os.sched_getaffinity(0))[:2]
        os.sched_setaffinity(processes[n].pid, cpus)

        def ready():
            with socket.socket() as sock:
                return sock.connect_ex(("127.0.0.1", n)) == 0

        wait(ready)

    shots = Path("runtime/screens")
    shots.mkdir(parents=True, exist_ok=True)
    try:
        launch(b)
        launch(a)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
            page = browser.new_page(base_url=base)
            api = page.request
            mb = browser.new_page(
                base_url=remote,
                http_credentials={"username": "demo", "password": password},
            )

            def post(path, body):
                res = api.post("/api/v1/" + path, data=body, headers=headers)
                assert res.ok, res.text()
                return res.json()

            headers = {}
            auth = dict(login="operator", password=password)
            post("users", dict(**auth, invite=invite))
            headers = {"X-CSRF-Token": post("sessions", auth)["csrf"]}
            mid = post(
                "meters",
                dict(
                    serial="001325",
                    location="Кухня",
                    kind="water",
                    digits=2,
                    scale=0,
                    mechanism="dial",
                ),
            )["id"]
            path = f"meters/{mid}/readings"

            def stats():
                return api.get("/api/v1/admin/integrations").json()["counts"]

            def send(i):
                return post(
                    path,
                    dict(
                        value=str(10 + i),
                        revision=i,
                        taken_at=f"2026-03-{i:02}T00:00:00Z",
                    ),
                )

            phase = "series"
            for i in range(1, 7):
                send(i)
            wait(lambda: stats().get("sent") == 6)
            halt(b)
            for i in range(7, 11):
                r = send(i)
            wait(lambda: stats().get("retry", 0) > 0)
            halt(a)
            phase = "restore"
            launch(b)
            launch(a)
            wait(lambda: stats().get("sent") == 10)
            assert api.patch(
                "/api/v1/" + path + "/" + r["id"],
                data=dict(value="21", revision=11),
                headers=headers,
            ).ok
            wait(lambda: stats().get("sent") == 11)
            mb.goto("/")
            report = mb.request.get("/api/v1/summary").json()
            assert report["measurements"] == 10 and report["events"] == 11
            assert report["meters"][0]["charge"] == "90.00"
            page.goto("/admin/integrations")
            expect(page.locator("tbody tr")).to_have_count(11)
            for p, name in [(page, "integrations"), (mb, "billing")]:
                for w in [1366, 390]:
                    p.set_viewport_size(dict(width=w, height=844))
                    assert p.evaluate(
                        "document.documentElement.scrollWidth<=innerWidth"
                    )
                    p.screenshot(path=shots / f"{name}-{w}.png", full_page=True)
            phase = "batch"

            page.goto("/capture")
            page.select_option("#meter", mid)

            def file(i):
                return dict(
                    name=f"{i}.png",
                    mimeType="image/png",
                    buffer=scene([3 + (i + 0.3) / 10, i + 0.3])[0],
                )

            page.set_input_files("#files", file(8))
            page.click("#send")
            page.wait_for_selector(".add")
            frame = page.locator(".frame img")
            frame.scroll_into_view_if_needed()
            for i in range(2):
                page.click(".clear")
                frame.scroll_into_view_if_needed()
                box = frame.bounding_box()
                page.mouse.move(box["x"] + i * box["width"] / 2 + 1, box["y"] + 1)
                page.mouse.down()
                page.mouse.move(
                    box["x"] + (i + 1) * box["width"] / 2 - 1,
                    box["y"] + box["height"] - 1,
                    steps=6,
                )
                page.mouse.up()
                if i:
                    page.select_option("details select", index=1)
                page.click(".add")
            page.click(".save")
            expect(page.locator(".raw")).to_have_text("38", timeout=12000)
            page.goto("/capture")
            page.select_option("#meter", mid)
            page.select_option("#batch", "group")
            page.fill("#stamp", "2026-04-04T10:00:00")
            page.set_input_files("#files", [file(i) for i in range(8)])
            page.click("#send")
            expect(page.locator("#progress")).to_contain_text(
                "Распознано 8", timeout=20000
            )
            expect(page.locator(".shot")).to_have_count(8)
            page.fill("[name=value]", "36")
            page.check(".review")
            page.click("#accept")
            expect(page.locator("#results")).to_contain_text("Показание подтверждено")
            wait(lambda: stats().get("sent") == 12)
            page.goto("/capture")
            page.select_option("#meter", mid)
            page.set_input_files("#files", [file(6), file(7)])
            for j in range(2):
                page.locator(".preview input").nth(j).fill(f"2026-04-0{5 + j}T10:00:00")
            page.click("#send")
            expect(page.locator(".review")).to_have_count(2, timeout=20000)
            for j, value in enumerate(["39", "38"]):
                page.locator("[name=value]").nth(j).fill(value)
                page.locator(".review").nth(j).check()
            page.click("#accept")
            expect(page.locator("#results .ok")).to_have_count(2)
            expect(page.locator("#results a")).to_have_count(2)
            wait(lambda: stats().get("sent") == 14)
            if os.getenv("MV_REAL_OCR") == "1":
                phase = "real_batch"
                drum = post(
                    "meters",
                    dict(
                        serial="555123",
                        location="Кухня",
                        kind="water",
                        digits=5,
                        scale=0,
                        mechanism="roller",
                    ),
                )["id"]
                page.goto("/capture")
                page.select_option("#meter", drum)
                page.set_input_files(
                    "#files", ["runtime/evaluation/zapadee-0045.jpg"] * 8
                )
                for j in range(8):
                    page.locator(".preview input").nth(j).fill(
                        f"2026-05-0{1 + j}T10:00:00"
                    )
                page.click("#send")
                expect(page.locator(".raw")).to_have_count(8, timeout=60000)
                assert page.locator(".raw").all_text_contents() == ["00980"] * 8
            browser.close()
    finally:
        stop.set()
        thread.join()
        for n in list(processes):
            halt(n)
        print(
            "peak_rss_sum_MiB",
            peak,
            "disk",
            sum(f.stat().st_size for f in tmp_path.glob("*.db")),
        )
