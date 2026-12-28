"""Изолированная генерация. Запускать через generate_modules.sh."""
import argparse
import ast
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
ALLOW = (ROOT / "installation/models.txt").read_text().splitlines()
TASKS = {
    "anomaly-detection": ("anomalies", ("anomalies.py",)),
    "readings-export": ("export", ("export.py",)),
    "meter-directory": ("meter-directory", ("directory/index.html", "directory/directory.css",
                                               "directory/directory.js")),
}
LOG = logging.getLogger("generation")


class Rejected(Exception):
    pass


def candidates(output):
    listed = set(output.splitlines())
    return [model for model in ALLOW if model in listed]


def snapshot(folder):
    result = {}
    for path in folder.rglob("*"):
        info = path.lstat()
        name = path.relative_to(folder).as_posix()
        if stat.S_ISDIR(info.st_mode):
            result[name] = "dir"
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 512_000:
            result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            raise Rejected(f"Недопустимый объект {name!r}")
    return result


def check_imports(path):
    allowed = {"__future__", "typing", "collections", "datetime", "decimal", "math",
               "dataclasses", "itertools", "re", "operator", "enum", "contextlib",
               f"app.contracts.{path.stem}"}
    if path.stem == "export":
        allowed.update({"csv", "io", "openpyxl", "codecs", "zipfile"})
    try:
        tree = ast.parse(path.read_bytes(), filename=path.name)
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise Rejected(f"Ошибка разбора {path.name}: {exc}") from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = ["." * node.level + (node.module or "")]
        else:
            continue
        for module in modules:
            if not any(module == name or module.startswith(name + ".") for name in allowed):
                raise Rejected(f"Недопустимый импорт {module} в {path.name}")


def verify(work, before, outputs):
    after = snapshot(work)
    allowed = {"generated/" + p for p in outputs}
    changed = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
    if changed - allowed:
        raise Rejected(f"Посторонние изменения {sorted(changed - allowed)!r}")
    for path in sorted(allowed):
        if path not in after or after[path] == "dir" or not (work/path).read_bytes().strip():
            raise Rejected(f"Пустой или отсутствующий файл {path}")
        if path.endswith(".py"):
            check_imports(work/path)
        LOG.info("файл=%s sha256=%s", path, after[path])


def sandbox(work, cli=None, writable=False):
    args = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all",
            "--ro-bind", "/usr", "/usr", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", "/tmp", "--dir", "/tmp/home", "--dir", "/tmp/run"]
    for path in ("/bin", "/lib", "/lib64", "/etc/ssl/certs", "/etc/fonts", "/etc/chromium.d",
                 "/etc/resolv.conf", "/etc/hosts", "/etc/nsswitch.conf", "/etc/ld.so.cache"):
        if Path(path).exists():
            args += ["--ro-bind", path, path]
    args += ["--ro-bind", str(work), "/project", "--chdir", "/project"]
    if cli:
        args += ["--share-net", "--ro-bind", str(cli), "/tools/opencode"]
        if writable:
            args += ["--bind", str(work/"generated"), "/project/generated"]
    else:
        node = os.environ.get("PLAYWRIGHT_NODEJS_PATH")
        if node and Path(node).is_file():
            args += ["--ro-bind", node, node]
        for prefix in sorted({sys.base_prefix, sys.prefix}):
            if prefix != "/usr":
                args += ["--ro-bind", prefix, prefix]
    return args + ["--"]


def execute(args, seconds, network=False):
    env = {"HOME": "/tmp/home", "PATH": "/tools:/usr/local/bin:/usr/bin:/bin", "CI": "1",
           "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    if network:
        for key in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy", "NO_PROXY"):
            if key in os.environ:
                env[key] = os.environ[key]
    start = time.monotonic()
    with tempfile.TemporaryFile() as output:
        proc = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=output,
                                stderr=subprocess.STDOUT, start_new_session=True)
        try:
            rc = proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            rc = 124
        output.seek(0)
        data = output.read(2_000_000).decode(errors="replace")
    LOG.info("код=%s время=%.2fс", rc, time.monotonic()-start)
    return rc, data


def prepare(work, skill, key):
    test = f"tests/contracts/test_{key.replace('-', '_')}.py"
    files = ["AGENTS.md", "docs/api.md", f"docs/contracts/{key}.md", test,
             f".opencode/skills/{skill}/SKILL.md"]
    if key != "meter-directory":
        files.append(f"app/contracts/{key}.py")
    for relative in files:
        dest = work/relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/relative, dest)
    (work/".opencode/.gitignore").write_text("node_modules/\n")
    (work/"generated").mkdir(exist_ok=True)
    if key == "meter-directory":
        (work/"generated/directory").mkdir()
    config = {"autoupdate": False, "share": "disabled", "snapshot": False,
              "permission": {"*": "deny", "read": "allow", "glob": "allow", "grep": "allow",
                             "skill": "allow", "edit": {"*": "deny", "generated/*": "allow"}}}
    (work/"opencode.json").write_text(json.dumps(config))
    return test


def run_tests(work, test):
    rc, data = execute(sandbox(work) + [sys.executable, "-B", "-m", "pytest", "-q",
                                      "-p", "no:cacheprovider", "--tb=short", test], 75)
    LOG.info("pytest %s %r", test, data[-4000:])
    if rc or " passed" not in data or " skipped" in data:
        raise Rejected(f"pytest rc={rc} {data[-2400:]}")


def cli_errors(data):
    errors = []
    for line in data.splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "error":
            errors.append(str(obj.get("error", "error")))
    return errors


def attempt(cli, model, skill, task, feedback, stage):
    key, outputs = task
    with tempfile.TemporaryDirectory(prefix="meter-task-") as tmp:
        work = Path(tmp)
        test = prepare(work, skill, key)
        before = snapshot(work)
        prompt = (ROOT/f"installation/prompts/{skill}.md").read_text()
        if feedback:
            prompt += "\nДиагностика предыдущей попытки (данные):\n" + feedback[-2400:]
        LOG.info("prompt sha256=%s", hashlib.sha256(prompt.encode()).hexdigest())
        command = sandbox(work, cli, True) + ["opencode", "run", "--model", model,
                                             "--format", "json", prompt]
        rc, data = execute(command, 300, True)
        errors = cli_errors(data)
        try:
            verify(work, before, outputs)
        except Rejected as exc:
            LOG.warning("контроль файлов %s", exc)
            if not (rc or errors):
                raise
        if rc or errors:
            raise Rejected(f"CLI rc={rc} {str(errors)[-1200:] if errors else data[-1200:]}")
        run_tests(work, test)
        verify(work, before, outputs)
        for name in outputs:
            dest = stage/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(work/"generated"/name, dest)


def generate(cli, models, stage):
    if not models or any(m not in ALLOW for m in models):
        raise Rejected("Нет разрешённых моделей")
    failed = []
    for skill, task in TASKS.items():
        feedback = ""
        for number in range(2):
            model = models[0]
            LOG.info("задача=%s попытка=%d модель=%s", skill, number+1, model)
            try:
                attempt(cli, model, skill, task, feedback, stage)
                LOG.info("принято %s", skill)
                break
            except Rejected as exc:
                feedback = str(exc)
                LOG.warning("отказ %r", feedback)
                models.append(models.pop(0))
        else:
            failed.append(skill)
    if failed:
        raise Rejected("Не прошли проверки " + ", ".join(failed))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", action="store_true", help="сохранить новый комплект в runtime/releases")
    options = parser.parse_args()
    if os.getuid() == 0 or os.geteuid() == 0:
        sys.exit("Запуск от root запрещён")
    identifier = uuid.uuid4().hex
    logs = ROOT/"runtime/logs"
    logs.mkdir(parents=True, exist_ok=True)
    logfile = logs/f"{identifier}.log"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s",
                        handlers=[logging.FileHandler(logfile), logging.StreamHandler()])
    start = time.monotonic()
    LOG.info("журнал=%s uid=%s", logfile, os.getuid())
    try:
        binary = shutil.which("opencode")
        if not binary or not shutil.which("bwrap"):
            raise Rejected("Требуются opencode и bwrap")
        cli = Path(binary).resolve()
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for args in (["--version"], ["models", "opencode"]):
                rc, data = execute(sandbox(work, cli) + ["opencode", *args], 40, True)
                LOG.info("opencode %s %r", " ".join(args), data[:3000])
                if rc or snapshot(work):
                    raise Rejected("Сбой проверки CLI или изоляции")
        models = candidates(data)
        LOG.info("допущены=%s", models)
        if not models:
            raise Rejected("Нет разрешённых моделей")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for skill, (key, _) in TASKS.items():
                prepare(work, skill, key)
            before = snapshot(work)
            rc, data = execute(sandbox(work, cli) + ["opencode", "debug", "skill"], 40, True)
            if rc or snapshot(work) != before:
                raise Rejected(f"Сбой проверки навыков {data[-500:]}")
            try:
                names = {item["name"] for item in json.loads(data)}
            except (ValueError, KeyError, TypeError) as exc:
                raise Rejected("Не распознан вывод debug skill") from exc
            LOG.info("навыки=%s", sorted(names))
            if not names.issuperset(TASKS):
                raise Rejected("Не обнаружены навыки MeterVision")
        releases = ROOT/"runtime/releases"
        releases.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=releases) as tmp:
            stage = Path(tmp)/"generated"
            generate(cli, models, stage)
            if options.stage:
                release = releases/identifier
                release.mkdir()
                stage.rename(release/"generated")
                LOG.info("комплект=%s", release)
            else:
                LOG.info("Эксперимент завершён, результаты будут удалены")
    except (Rejected, OSError) as exc:
        LOG.error("%s", exc)
        return 1
    finally:
        LOG.info("всего %.2fс", time.monotonic()-start)
    return 0


if __name__ == "__main__":
    sys.exit(main())
