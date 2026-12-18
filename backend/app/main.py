"""Tagrail API — agentic AWS tag-compliance platform."""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from . import scheduler
from .config import get_settings
from .database import SessionLocal, init_db
from .routers import accounts, agents, ai, auth, aws_errors, inventory, remediation, reports, settings as settings_router
from .routers import taxonomy, users, value_imports
from .seed import seed_database
from .services import scanner, value_stats

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tagrail")
settings = get_settings()


def _warm_tag_index() -> None:
    db = SessionLocal()
    try:
        value_stats.tag_index(db)
    except Exception:  # noqa: BLE001 — best effort, rebuilt on first request otherwise
        log.exception("Tag index warm-up failed")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.assert_production_ready()
    init_db()
    db = SessionLocal()
    try:
        seed_database(db)
        from .ai import jobs as ai_jobs

        if recovered := ai_jobs.recover_interrupted(db):
            log.warning("%d interrupted AI job(s) marked as failed.", recovered)
        if settings.scheduler_enabled:
            if recovered := scanner.recover_interrupted(db):
                log.warning("%d interrupted run(s) marked as failed.", recovered)
            scheduler.start()
            scheduler.reload_jobs(db)
    finally:
        db.close()
    threading.Thread(target=_warm_tag_index, name="warm-tag-index", daemon=True).start()
    log.info("Tagrail %s started (%s).", settings.app_version, settings.app_env)
    yield
    scheduler.shutdown()


_is_prod = settings.app_env == "production"
app = FastAPI(
    title="Tagrail API",
    version=settings.app_version,
    description="Agentic AWS tag-compliance: taxonomy, detection, attribution, remediation.",
    lifespan=lifespan,
    docs_url=None if _is_prod else "/api/docs",
    redoc_url=None,
    openapi_url=None if _is_prod else "/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list({*settings.cors_origins, settings.frontend_url}),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cache-Control", "no-store")
    if _is_prod:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


for r in (
    auth.router, users.router, users.roles_router, accounts.router,
    taxonomy.router, inventory.router, inventory.scans_router,
    aws_errors.router, remediation.router, remediation.jobs_router, agents.router,
    reports.router, reports.audit_router, settings_router.router, ai.router, value_imports.router,
):
    app.include_router(r)


@app.get("/health", include_in_schema=False)
@app.get("/api/health", include_in_schema=False)
def health():
    return {"status": "ok", "version": settings.app_version}
