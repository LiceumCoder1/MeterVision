from playwright.sync_api import expect, sync_playwright
import shutil
import csv
from test_web import SIZES, fill, seed, server, snap  # noqa: F401


def test_admin_panel(server, tmp_path):
    url, invite = server
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        context = browser.new_context(base_url=url, locale="ru-RU", has_touch=True)
        page = context.new_page()
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto("/register")
        fill(page, "Ирина")
        seed(page)
        assert page.goto("/admin/users").status == 403
        page.goto("/register")
        page.click("summary")
        page.fill("[name=invite]", invite)
        fill(page, "Александр")
        page.goto("/admin")
        page.wait_for_selector("#stats article")
        expect(page.locator("#stats")).to_contain_text("36")
        expect(page.locator("canvas")).to_have_count(5)
        page.select_option("#period", "7")
        page.click("#apply")
        expect(page.locator("#stats")).to_contain_text("Ожидают анализа · 9")
        page.goto("/admin/users")
        page.fill("[name=q]", "ирин")
        page.click("#apply")
        expect(page.locator("tbody tr")).to_have_count(1)

        def change(selector, expected):
            page.click("td button")
            page.once("dialog", lambda d: d.accept())
            page.click(selector)
            expect(page.locator("dialog")).not_to_be_visible()
            expect(page.locator("tbody")).to_contain_text(expected)

        change("#role", "Администратор")
        change("#role", "Пользователь")
        change("#block", "Заблокирован")
        change("#block", "Активен")
        page.goto("/admin/policy")
        page.wait_for_selector("#version:not(:empty)")
        page.fill("[name=min_seconds]", "30")
        page.click("#save")
        expect(page.locator("#notice")).to_contain_text("границы")
        page.fill("[name=min_seconds]", "20")
        page.fill("[name=growth_percent]", "46,75")
        page.click("#save")
        expect(page.locator("#status")).to_contain_text("сохранены")
        page.select_option("#resource", "electricity")
        expect(page.locator("[name=growth_percent]")).to_have_value("50.00")
        page.goto("/admin/reports")
        with page.expect_download() as download:
            page.click("#csv")
        dest = tmp_path / "report.csv"
        download.value.save_as(dest)
        with dest.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f, delimiter=";"))
        assert rows[0]["Замеры"] == "36" and len(rows) == 5
        page.goto("/admin/audit?action=policy.create")
        expect(page.locator("tbody")).to_contain_text("Настройка анализа")
        page.click("td button")
        expect(page.locator("#body")).to_contain_text("46.75")
        page.goto("/admin/users")
        page.wait_for_selector("tbody")
        page.route("**/api/v1/admin/users?*", lambda r: r.abort())
        page.click("#apply")
        expect(page.locator("#notice")).to_contain_text("Нет связи")
        page.unroute("**/api/v1/admin/users?*")
        for section, selector in [
            ("", "#stats article"),
            ("users", "tbody"),
            ("readings", "tbody"),
            ("anomalies", "#status.warning"),
            ("policy", "#version:not(:empty)"),
            ("reports", "tbody"),
            ("audit", "tbody"),
        ]:
            page.goto("/admin" + ("/" + section if section else ""))
            page.wait_for_selector(selector)
            if section == "anomalies":
                expect(page.locator("#status")).to_contain_text("не установлен")
            for width, height in SIZES:
                page.set_viewport_size({"width": width, "height": height})
                if width <= 768:
                    page.tap("#menu")
                    expect(page.locator("nav a[href='/meters']")).to_be_visible()
                    page.tap("#shade", position={"x": width - 10, "y": 50})
                snap(page, "admin-" + (section or "overview"))
                if section in ("users", "readings", "audit"):
                    page.locator("td button").first.click()
                    expect(page.locator("dialog")).to_be_visible()
                    assert page.locator("dialog").evaluate(
                        "el=>el.scrollWidth<=el.clientWidth"
                    )
                    page.click("#close")
        # Данные только для проверки вывода. Имитация ответа API не является анализатором.
        literal = "<img src=x onerror=alert(1)>"
        event = {
            "id": "1",
            "meter_id": "1",
            "reading_id": "1",
            "event": "growth",
            "message": literal,
            "name": literal,
            "serial": "001",
            "login": "Ирина",
            "unit": "м³",
            "kind": "water",
            "value": "1.0",
            "created_at": "2026-03-04T00:00:00Z",
            "version": "1",
            "growth_percent": "50",
            "min_seconds": 1,
            "max_seconds": 3,
        }
        page.route(
            "**/api/v1/admin/anomalies?*",
            lambda r: r.fulfill(
                json={
                    "items": [event],
                    "available": True,
                    "pending": 0,
                    "growth": 1,
                    "interval": 0,
                    "meters": 1,
                    "series": [{"day": "2026-03-04", "n": 1}],
                    "next_cursor": None,
                }
            ),
        )
        page.goto("/admin/anomalies")
        expect(page.locator("tbody")).to_contain_text(literal)
        expect(page.locator("tbody img")).to_have_count(0)
        expect(page.locator("canvas")).to_have_count(1)
        page.goto("/admin/policy")
        page.wait_for_selector("#version:not(:empty)")
        tab = page.context.new_page()
        tab.goto("/admin/policy")
        tab.click("#save")
        expect(tab.locator("#status")).to_contain_text("сохранены")
        page.click("#save")
        expect(page.locator("#notice")).to_contain_text("уже изменены")
        tab.close()
        assert not errors, errors
        browser.close()
