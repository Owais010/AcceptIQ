import hmac
from fastapi import APIRouter, Depends, Header, HTTPException
from sqlmodel import Session

from app.core.config import settings
from app.core.db import engine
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
