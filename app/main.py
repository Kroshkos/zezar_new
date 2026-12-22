import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.httpsredirect import HTTPSRedirectMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from starlette.exceptions import HTTPException

from . import (
    auth,
    backup,
    dilts,
    discussion,
    events,
    execution,
    exports,
    files,
    harada,
    inbox,
    live,
    ops,
    orgs,
    passwords,
    plans,
    scheduler,
    spaces,
    telegram,
    transfer,
    versions,
)
from .db import engine

if not os.getenv("SESSION_SECRET"):
    raise RuntimeError("Set SESSION_SECRET")


@asynccontextmanager
async def lifespan(app):
    from .harada_acl import clean

    if clean():
        with engine.connect() as db:
            if (
                db.scalar(
                    text("SELECT name FROM deployment_edition WHERE id='edition'")
                )
                != "harada-clean"
            ):
                raise RuntimeError("Нужен чистый том Цезаря Харада")
    # Bound simultaneous SQLite requests before they occupy worker threads or connections.
    # Defer excess requests asynchronously; retain a separate slot for writers.
    app.state.read_slots = asyncio.Semaphore(2)
    app.state.write_slots = asyncio.Semaphore(1)
    secret = os.getenv("TELEGRAM_BOT_TOKEN")
    job = asyncio.create_task(telegram.worker(secret)) if secret else None
    backup_job = (
        asyncio.create_task(backup.worker())
        if os.getenv("BACKUP_WORKER", "true") == "true"
        else None
    )
    kanban_job = (
        asyncio.create_task(scheduler.worker())
        if os.getenv("KANBAN_WORKER", "true") == "true"
        else None
    )
    dilts_job = (
        asyncio.create_task(dilts.worker())
        if os.getenv("DILTS_WORKER", "true") == "true"
        else None
    )
    try:
        yield
    finally:
        if dilts_job:
            dilts_job.cancel()
            with suppress(asyncio.CancelledError):
                await dilts_job
        if kanban_job:
            kanban_job.cancel()
            with suppress(asyncio.CancelledError):
                await kanban_job
        if backup_job:
            backup_job.cancel()
            with suppress(asyncio.CancelledError):
                await backup_job
        if job:
            job.cancel()
            with suppress(asyncio.CancelledError):
                await job


app = FastAPI(
    lifespan=lifespan,
    title="Цезарь · И6",
    version="2.0-draft",
    openapi_url="/api/v1/openapi.json",
    redoc_url=None,
)
app.add_middleware(HTTPSRedirectMiddleware)


@app.exception_handler(HTTPException)
def error(r, e):
    if e.status_code == 409 and hasattr(r.state, "conflict"):
        tid, aid, wid, pid, restricted = r.state.conflict
        with engine.begin() as db:
            events.send(db, tid, aid, "edit_conflict", wid, pid, restricted)
    return JSONResponse(
        e.detail
        if isinstance(e.detail, dict)
        else dict(code=str(e.status_code), message="Ошибка запроса", details=None),
        status_code=e.status_code,
    )


@app.exception_handler(RequestValidationError)
async def invalid(r, e):
    return JSONResponse(
        dict(
            code="422",
            message="Проверьте данные",
            details=[v["loc"] for v in e.errors()],
        ),
        status_code=422,
    )


@app.middleware("http")
async def headers(r: Request, next_call):
    start = time.monotonic()
    rid = uuid4().hex
    slots = None
    if engine.dialect.name == "sqlite" and r.url.path.startswith("/api/v1/"):
        slots = getattr(
            r.app.state,
            "read_slots" if r.method in ("GET", "HEAD", "OPTIONS") else "write_slots",
            None,
        )
    if slots is None:
        res = await next_call(r)
    else:
        async with slots:
            res = await next_call(r)
    ops.observe(r.method, res.status_code, (time.monotonic() - start) * 1000)
    h = res.headers
    h["X-Request-ID"] = rid
    h["Strict-Transport-Security"] = "max-age=31536000"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "no-referrer"
    h["X-Content-Type-Options"] = "nosniff"
    h["Cache-Control"] = "no-store"
    h["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
    )
    if r.url.path == "/docs":
        h["Content-Security-Policy"] += (
            "; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'"
        )
    if (
        hasattr(r.state, "uid")
        and res.status_code < 400
        and "__Host-session" in r.cookies
        and r.url.path not in ("/api/v1/auth/logout", "/api/v1/auth/password/change")
    ):
        res.set_cookie(
            "__Host-session",
            r.cookies["__Host-session"],
            httponly=True,
            secure=True,
            samesite="lax",
            max_age=2592000,
        )
    logging.getLogger("uvicorn.error").info(
        json.dumps(
            dict(
                request_id=rid,
                user_id=getattr(r.state, "uid", None),
                tenant_id=getattr(r.state, "tid", None),
                status=res.status_code,
                ms=round((time.monotonic() - start) * 1000),
            )
        )
    )
    return res


for module in (
    auth,
    passwords,
    harada,
    orgs,
    spaces,
    plans,
    discussion,
    files,
    inbox,
    live,
    versions,
    transfer,
    exports,
    ops,
    execution,
    dilts,
):
    app.include_router(module.router, prefix="/api/v1")
app.add_api_route(
    "/auth/yandex/callback", auth.callback, methods=["GET"], include_in_schema=False
)


@app.get("/health")
def health():
    try:
        with engine.connect() as db:
            return {"ok": True, "maintenance": ops.banner(db)}
    except Exception:
        return {"ok": True}


@app.get("/ready")
def ready():
    try:
        with engine.connect() as db:
            if db.scalar(text("SELECT version_num FROM alembic_version")) == "011":
                return health()
    except Exception:
        pass
    return JSONResponse({"ok": False}, 503)


app.mount("/assets", StaticFiles(directory="web/dist/assets", check_dir=False))


@app.get("/", include_in_schema=False)
def index():
    return FileResponse("web/dist/index.html")


# §9.3, §15. Authentication is enforced in Context, including on DELETE.
generate_schema = app.openapi


def schema():
    spec = generate_schema()
    spec["components"]["securitySchemes"] = {
        "session": {"type": "apiKey", "in": "cookie", "name": "__Host-session"},
        "loginCsrf": {"type": "apiKey", "in": "cookie", "name": "__Host-login-csrf"},
        "csrf": {
            "type": "apiKey",
            "in": "header",
            "name": "X-CSRF-Token",
            "description": "Значение csrf_token из GET /api/v1/me или /auth/password/csrf для входа",
        },
    }
    for path, methods in spec["paths"].items():
        if path.startswith("/api/v1/") and "/auth/yandex/" not in path:
            for method, op in methods.items():
                authz = {"session": []}
                if method not in ("get", "head", "options"):
                    authz["csrf"] = []
                if path == "/api/v1/auth/password/csrf":
                    authz = {}
                elif path == "/api/v1/auth/password/login":
                    authz = {"loginCsrf": [], "csrf": []}
                op["security"] = [authz] if authz else []
                if path in (
                    "/api/v1/auth/password/login",
                    "/api/v1/auth/password/change",
                ):
                    op["responses"]["429"] = {"description": "Слишком много попыток"}
                for code, desc in [
                    ("401", "Требуется вход"),
                    ("403", "Доступ запрещён"),
                    ("404", "Не найдено"),
                ]:
                    op["responses"][code] = {"description": desc}
                if path in ("/api/v1/comments/{id}/attachments",) and method == "post":
                    op["responses"].update(
                        {
                            "413": {"description": "Файл больше 10 МБ"},
                            "415": {"description": "Недопустимый формат"},
                        }
                    )
                if path.startswith(
                    (
                        "/api/v1/plans/",
                        "/api/v1/import",
                        "/api/v1/comments",
                        "/api/v1/attachments",
                        "/api/v1/presence",
                        "/api/v1/sse",
                    )
                ) or path.endswith(("/activity", "/export")):
                    op["responses"]["423"] = {"description": "План заблокирован [D84]"}
                if "csrf" in authz:
                    op["responses"]["409"] = {
                        "description": "Конфликт состояния или версии"
                    }
                op["responses"]["422"] = {"description": "Ошибка валидации"}
    spec["x-websocket"] = {
        "path": "/api/v1/ws",
        "query": ["plan_id"],
        "auth": "__Host-session + Origin",
        "messages": "server-to-client JSON",
    }
    return spec


app.openapi = schema
