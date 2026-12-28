"""Проверки оркестратора без кода трёх компонентов."""
import os
from pathlib import Path
import re
import subprocess
import sys
import pytest
from scripts import generate_modules as gen


def test_pdf_allowlist():
    pdf = subprocess.check_output(["pdftotext", str(gen.ROOT/"TASK.pdf"), "-"], text=True)
    assert gen.ALLOW == re.findall(r"opencode/[\w.-]+-free", pdf)
    assert len(set(gen.ALLOW)) == 11


def test_exact_matching():
    assert gen.candidates("opencode/big-pickle\nopencode/hy4-flash-free\n"
                          "opencode/beam-free-extra\nopencode/beam-free\nopencode/beam-free") == [gen.ALLOW[0]]
    assert gen.candidates("other/beam-free") == []


@pytest.mark.parametrize("skill", gen.TASKS)
def test_copy(skill, tmp_path):
    key, outputs = gen.TASKS[skill]
    test = gen.prepare(tmp_path, skill, key)
    assert (tmp_path/test).is_file()
    assert not list((tmp_path/"generated").rglob("*.*"))
    assert not (tmp_path/".git").exists()
    assert skill in (tmp_path/f".opencode/skills/{skill}/SKILL.md").read_text()
    with pytest.raises(gen.Rejected, match="отсутствующий"):
        gen.verify(tmp_path, gen.snapshot(tmp_path), outputs)


@pytest.mark.parametrize("action", ["test", "contract", "link", "hardlink", "extra", "deleted"])
def test_reject_changes(tmp_path, action):
    test = gen.prepare(tmp_path, "anomaly-detection", "anomalies")
    before = gen.snapshot(tmp_path)
    output = tmp_path/"generated/anomalies.py"
    if action == "test":
        (tmp_path/test).write_text("changed")
    elif action == "contract":
        (tmp_path/"app/contracts/anomalies.py").write_text("changed")
    elif action == "link":
        output.symlink_to(tmp_path/test)
    elif action == "hardlink":
        output.hardlink_to(tmp_path/test)
    elif action == "extra":
        (tmp_path/"generated/other").touch()
    else:
        (tmp_path/test).unlink()
    with pytest.raises(gen.Rejected, match="Посторонние|Недопустимый"):
        gen.verify(tmp_path, before, ("anomalies.py",))


def test_feedback_and_budget(tmp_path, monkeypatch):
    calls = []

    def fail(cli, model, skill, task, feedback, stage):
        calls.append((skill, model, feedback))
        raise gen.Rejected("pytest: assertion failed")

    monkeypatch.setattr(gen, "attempt", fail)
    with pytest.raises(gen.Rejected, match="Не прошли"):
        gen.generate(None, gen.ALLOW[:6], tmp_path)
    assert [s for s, _, _ in calls] == [s for s in gen.TASKS for _ in range(2)]
    assert [m for _, m, _ in calls] == gen.ALLOW[:6]
    assert [f for _, _, f in calls] == ["", "pytest: assertion failed"] * 3
    assert not list(tmp_path.iterdir())


def test_error_event():
    assert gen.cli_errors('{"type":"error","error":"429"}') == ["429"]


def test_timeout():
    assert gen.execute([sys.executable, "-c", "import time; time.sleep(5)"], 0.1)[0] == 124


def test_closed_stdin():
    assert gen.execute([sys.executable, "-c", "print(input())"], 3)[0] != 0


def test_no_root(monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(sys, "argv", ["generate_modules.py"])
    with pytest.raises(SystemExit, match="root"):
        gen.main()


def test_no_models(tmp_path):
    with pytest.raises(gen.Rejected, match="Нет разрешённых"):
        gen.generate(None, [], tmp_path)


def test_forbidden_import(tmp_path):
    path = tmp_path/"untrusted.py"
    path.write_text("import subprocess")
    with pytest.raises(gen.Rejected, match="импорт"):
        gen.check_imports(path)


def test_other_provider(tmp_path):
    with pytest.raises(gen.Rejected, match="Нет разрешённых"):
        gen.generate(None, ["other/beam-free"], tmp_path)
