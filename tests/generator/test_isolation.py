"""Требует работающий bubblewrap, venv и установленный Chromium."""
from pathlib import Path
import sys
from scripts import generate_modules as gen


def test_read_only(tmp_path):
    gen.prepare(tmp_path, "anomaly-detection", "anomalies")
    probe = """
from pathlib import Path
for p in ['AGENTS.md','tests/contracts/test_anomalies.py','app/contracts/anomalies.py','generated/probe']:
    try:
        Path(p).write_text("probe")
    except OSError:
        continue
    raise AssertionError(p)
assert not Path('/workspace/MeterVision').exists()
"""
    rc, data = gen.execute(gen.sandbox(tmp_path) + [sys.executable, "-c", probe], 10)
    assert rc == 0, data


def test_writer_mount(tmp_path):
    gen.prepare(tmp_path, "anomaly-detection", "anomalies")
    args = gen.sandbox(tmp_path, Path("/usr/bin/touch"), True)
    rc, data = gen.execute(args + ["opencode", "generated/probe", "AGENTS.md"], 10)
    assert rc != 0 and "Read-only" in data
    assert (tmp_path/"generated/probe").exists()


def test_browser(tmp_path):
    probe = """
import pytest, jinja2, openpyxl, shutil
from playwright.sync_api import sync_playwright
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
    page = browser.new_page()
    assert page.evaluate("1+1") == 2
    browser.close()
"""
    rc, data = gen.execute(gen.sandbox(tmp_path) + [sys.executable, "-c", probe], 25)
    assert rc == 0, data
