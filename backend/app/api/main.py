import hmac
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlmodel import Session

from app.core.config import settings
from app.core.db import engine
from app.modules.organizations.service import rate_limit
from app.modules.organizations.routes import router as workspace
from app.modules.requirements.routes import router as requirements
from app.modules.releases.routes import router as releases
from app.modules.evidence.routes import router as evidence
from app.modules.issues.routes import router as issues
from app.modules.signoff.routes import router as signoff
from app.modules.support.routes import router as support

api_router = APIRouter()
api_router.include_router(workspace)
api_router.include_router(requirements)
api_router.include_router(releases)
api_router.include_router(evidence)
api_router.include_router(issues)
api_router.include_router(signoff)
api_router.include_router(support)


_NO_STORE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
    "CDN-Cache-Control": "no-store",
    "Vercel-CDN-Cache-Control": "no-store",
}


def _verify_health_monitor_bearer(
    request: Request,
    authorization: str | None = Header(default=None),
) -> None:
    rate_limit(request, "db_health", limit=30, seconds=60)
    if request.query_params:
        raise HTTPException(status_code=400, detail="Monitoring credentials must not appear in URL query parameters.")
    secret = (settings.DB_HEALTH_MONITOR_SECRET or "").strip()
    if not secret:
        raise HTTPException(
            status_code=503,
            detail="Database health monitoring unavailable.",
            headers=_NO_STORE_HEADERS,
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={**_NO_STORE_HEADERS, "WWW-Authenticate": "Bearer"},
        )
    provided = authorization[7:].strip()
    if not provided or not hmac.compare_digest(provided, secret):
        raise HTTPException(
            status_code=403,
            detail="Forbidden",
            headers=_NO_STORE_HEADERS,
        )


@api_router.get("/internal/database-health", tags=["health"], include_in_schema=False)
def database_health_monitor(_: None = Depends(_verify_health_monitor_bearer)) -> Response:
    """
    Authenticated read-only PostgreSQL availability check for scheduled monitoring.
    Executes SELECT 1 directly against the primary database without returning infrastructure or tenant metadata.
    """
    try:
        with engine.connect() as connection:
            if connection.dialect.name == "postgresql":
                with connection.begin():
                    connection.execute(text("SET LOCAL statement_timeout = '5000'"))
                    val = connection.execute(text("SELECT 1")).scalar_one()
            else:
                val = connection.execute(text("SELECT 1")).scalar_one()
        if val != 1:
            raise RuntimeError("Unexpected connectivity result")
    except Exception:
        return JSONResponse(status_code=503, content={"status": "unavailable"}, headers=_NO_STORE_HEADERS)
    return Response(status_code=204, headers=_NO_STORE_HEADERS)


def _verify_cron_bearer(authorization: str | None = Header(default=None)) -> None:
    if not settings.CRON_SECRET:
        if settings.FASTAPI_ENV == "production" or settings.IS_SERVERLESS:
            raise HTTPException(status_code=503, detail="Cron endpoint unavailable: CRON_SECRET not configured.")
        return
    expected = f"Bearer {settings.CRON_SECRET}"
    if not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="Unauthorized cron invocation")


@api_router.api_route("/internal/cron/outbox", methods=["GET", "POST"], tags=["health"], include_in_schema=False)
def drain_outbox_cron(_: None = Depends(_verify_cron_bearer)) -> dict:
    """Vercel Hobby daily cron handler (and manual outbox retry sweep) reusing worker iteration logic."""
    from app.modules.issues.service import check_and_dispatch_reminders, process_jira_outbox
    from app.worker import run_worker_iteration

    processed = 0
    with Session(engine) as db:
        for _ in range(10):
            job_id = run_worker_iteration(db, worker_id="vercel-cron", lease_seconds=60)
            if not job_id:
                break
            processed += 1
        jira_res = process_jira_outbox(db)
        rem_res = check_and_dispatch_reminders(db)
        jira_synced = jira_res if isinstance(jira_res, int) else len(jira_res)
        reminders_dispatched = rem_res if isinstance(rem_res, int) else len(rem_res)
    return {
        "status": "ok",
        "processed_jobs": processed,
        "jira_synced": jira_synced,
        "reminders_dispatched": reminders_dispatched,
    }
