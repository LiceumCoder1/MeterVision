"""Ядро API. Каталог подключаемых модулей задаётся только оператором выпуска."""

from contextlib import asynccontextmanager
import os
import secrets
import time
from collections import deque
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from app.api import admin, auth, meters, readings
from app.api.common import fail
from app.storage.db import database
from app.vision.worker import Worker

API = "/api/v1"


def load(path, name):
    spec = spec_from_file_location("generated." + path.stem, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    port = getattr(module, name)
    if not callable(port):
        raise RuntimeError(f"Недоступен порт {name}")
    return port


def create_app(path=None, *, origin=None, generated=None):
    @asynccontextmanager
    async def lifespan(app):
        worker = Worker(app.state.engine)
        worker.thread.start()
        try:
            yield
        finally:
            worker.stop.set()
            worker.thread.join(timeout=15)

    app = FastAPI(title="MeterVision", version="1.0", lifespan=lifespan)
    app.state.engine = database(path)
    origin = (origin or os.getenv("MV_ORIGIN", "http://127.0.0.1:8000")).rstrip("/")
    app.state.secure = origin.startswith("https://")
    app.state.analyzer = app.state.writer = None
    directory = None
    if generated:
        root = Path(generated).resolve()
        directory = root / "directory"
        for file in ("index.html", "directory.css", "directory.js"):
            if not (directory / file).is_file():
                raise RuntimeError("Неполный комплект OpenCode")
        app.state.analyzer = load(root / "anomalies.py", "analyze")
        app.state.writer = load(root / "export.py", "write_history")
        app.mount("/generated/directory", StaticFiles(directory=directory))
    attempts = {}

    def error(request, status, code, message, field=None):
        return JSONResponse(
            dict(code=code, message=message, field=field, request_id=request.state.rid),
            status_code=status,
        )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        request.state.rid = secrets.token_hex(8)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if (
                request.headers.get("origin", origin) != origin
                or request.headers.get("sec-fetch-site") == "cross-site"
            ):
                return error(request, 403, "origin", "Недопустимый источник")
            length = request.headers.get("content-length", "0")
            maximum = (
                81_000_000
                if request.url.path.rstrip("/").endswith("/photos")
                else 65536
            )
            if (
                "transfer-encoding" in request.headers
                or not length.isdecimal()
                or len(length) > 10
                or int(length) > maximum
            ):
                return error(request, 413, "size", "Превышен размер запроса")
            if request.url.path.rstrip("/") in (API + "/users", API + "/sessions"):
                ip = request.client.host if request.client else "local"
                t = time.monotonic()
                times = attempts.setdefault(ip, deque())
                while times and times[0] < t - 60:
                    times.popleft()
                if len(times) >= 20:
                    return error(request, 429, "rate", "Повторите через минуту")
                times.append(t)
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.rid
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        if isinstance(exc.detail, dict) and "code" in exc.detail:
            return error(request, exc.status_code, **exc.detail)
        return error(request, exc.status_code, "http", "Ошибка запроса")

    @app.exception_handler(RequestValidationError)
    async def validation(request, exc):
        return error(
            request,
            422,
            "invalid_input",
            "Проверьте поле",
            str(exc.errors()[0]["loc"][-1]),
        )

    @app.exception_handler(IntegrityError)
    async def conflict(request, exc):
        return error(
            request, 409, "conflict", "Дубликат или нарушение целостности данных"
        )

    @app.exception_handler(OperationalError)
    async def storage(request, exc):
        if getattr(exc.orig, "sqlite_errorcode", None) == 13:
            return error(request, 507, "disk", "Недостаточно места")
        return error(request, 503, "database", "Хранилище недоступно")

    for module in (auth, meters, readings, admin):
        app.include_router(module.router, prefix=API)

    @app.get(API + "/health/ready")
    def ready():
        with app.state.engine.connect() as conn:
            conn.execute(text("SELECT id FROM anomaly_settings LIMIT 1")).scalar_one()
        return Response(status_code=204 if directory else 503)

    @app.get("/meters", response_class=HTMLResponse)
    def render_directory(request: Request, actor: auth.Actor):
        if not directory:
            fail(503, "directory_missing", "Справочник ещё не установлен")
        env = Environment(
            loader=FileSystemLoader(
                [directory, Path(__file__).parent / "web/templates"]
            ),
            autoescape=True,
            undefined=StrictUndefined,
        )
        return env.get_template("index.html").render(
            viewer=auth.public(actor),
            csrf_token=request.cookies.get("mv_csrf", ""),
            api_base=API,
        )

    return app


app = create_app(generated=os.getenv("MV_GENERATED"))
