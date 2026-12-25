"""The web application: security middleware, static files and one router per part."""

import sqlite3
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .db import get_db
from .web import billing_routes, bot_routes, calendar_routes, webhook_routes
from .web.render import page

LOCAL_HOSTS = {"127.0.0.1", "localhost", "testserver"}
WEBHOOK_PREFIX = "/webhooks/"
CSP = "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"


def _hostname(value: str) -> str:
    try:
        return urlsplit(value if "//" in value else f"//{value}").hostname or ""
    except ValueError:
        return ""


def _refusal(request: Request) -> str | None:
    """Why this request may not reach the dashboard. The webhook has its own signature check."""
    if request.url.path.startswith(WEBHOOK_PREFIX):
        return None
    host = request.headers.get("host", "")
    if _hostname(host) not in LOCAL_HOSTS:
        return "This dashboard only answers on this computer."
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin", "")
        if urlsplit(origin).netloc != host:
            return "This request did not come from the dashboard."
    return None


def create_app() -> FastAPI:
    app = FastAPI(title="Rental host autopilot", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        refusal = _refusal(request)
        if refusal:
            return PlainTextResponse(refusal, status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    @app.get("/", response_class=HTMLResponse)
    def overview(request: Request, db: sqlite3.Connection = Depends(get_db)):
        today = config.today().isoformat()
        stays = db.execute(
            """SELECT b.*, p.name AS property_name FROM bookings b
               JOIN properties p ON p.id = b.property_id
               WHERE b.check_out >= ? AND b.kind != 'block' AND b.status != 'cancelled'
               ORDER BY b.check_in LIMIT 10""",
            (today,),
        ).fetchall()
        todo = db.execute(
            """SELECT
                 (SELECT COUNT(*) FROM bookings WHERE kind = 'unconfirmed' AND status = 'active')
                   AS unconfirmed,
                 (SELECT COUNT(*) FROM bookings WHERE status = 'missing') AS missing,
                 (SELECT COUNT(*) FROM bookings WHERE kind = 'stay' AND status = 'active'
                    AND room_total_cents IS NULL) AS unpriced,
                 (SELECT COUNT(*) FROM invoices WHERE status = 'draft') AS drafts,
                 (SELECT COUNT(*) FROM invoices WHERE status IN ('failed', 'unknown')) AS problems,
                 (SELECT COUNT(*) FROM conversations WHERE needs_host = 1) AS waiting"""
        ).fetchone()
        return page(request, "overview.html", stays=stays, todo=todo, today=today)

    app.mount(
        "/static", StaticFiles(directory=Path(__file__).parent / "web" / "static"), name="static"
    )
    app.include_router(calendar_routes.router)
    app.include_router(billing_routes.router)
    app.include_router(bot_routes.router)
    app.include_router(webhook_routes.router)
    return app
