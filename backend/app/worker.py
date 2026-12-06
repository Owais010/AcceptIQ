"""
AcceptIQ Durable Background Worker
Pulls jobs from JobOutbox with FOR UPDATE SKIP LOCKED concurrency control.
Handles jira.sync, reminders.dispatch, lease heartbeats, and exponential retry backoff.
"""

import sys
import threading
import time
import signal
import uuid
import logging
from typing import Optional
from sqlmodel import Session

from app.core.db import engine
# Ensure all models are registered in SQLModel metadata before worker accesses ORM
import app.modules.organizations.models  # noqa: F401
import app.modules.requirements.models  # noqa: F401
import app.modules.releases.models  # noqa: F401
import app.modules.evidence.models  # noqa: F401
import app.modules.issues.models  # noqa: F401
import app.modules.signoff.models  # noqa: F401

from app.modules.releases.queue import (
    claim_job_by_id,
    claim_next_job,
    complete_job,
    fail_job,
    mark_job_dispatched,
    renew_job_lease,
)
from app.modules.issues.service import sync_issue_to_jira, check_and_dispatch_reminders

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [AcceptIQ-Worker] %(message)s"
)
logger = logging.getLogger("worker")

_SHUTDOWN = False

def handle_signal(sig, frame):
    global _SHUTDOWN
    logger.info(f"Received signal {sig}. Gracefully shutting down worker...")
    _SHUTDOWN = True

def process_single_job(db: Session, job) -> bool:
    """
    Executes a claimed outbox job based on its kind.
    Returns True if successfully processed, False otherwise.
    """
    logger.info(f"Processing job {job.id} (kind: {job.kind}, attempt {job.attempts}/{job.max_attempts})")
    
    if job.kind == "jira.sync":
        issue_id_str = job.payload.get("issue_id")
        if not issue_id_str:
            raise ValueError(f"Job {job.id} payload missing 'issue_id'")
        issue_id = uuid.UUID(issue_id_str)
        sync_issue_to_jira(db, issue_id)
        return True

    elif job.kind == "reminders.dispatch":
        release_id_str = job.payload.get("release_id")
        release_id = uuid.UUID(release_id_str) if release_id_str else None
        check_and_dispatch_reminders(db, release_id=release_id)
        return True

    elif job.kind in ("email.invitation", "email.dispatch"):
        payload = job.payload or {}
        if payload.get("external_dispatched"):
            logger.info(f"Job {job.id} ({job.kind}) already marked dispatched; skipping duplicate email send.")
            return True
        email = payload.get("email")
        subject = payload.get("subject", "Join your AcceptIQ workspace")
        path = payload.get("path", "invite/accept")
        token = payload.get("token")
        if not email or not token:
            raise ValueError(f"Job {job.id} payload missing required 'email' or 'token'")
        from sqlmodel import select
        from app.modules.organizations.models import ActionToken
        from app.modules.organizations.service import digest, send_action_email

        tok_rec = db.exec(select(ActionToken).where(ActionToken.token_hash == digest(token))).first()
        if tok_rec and tok_rec.consumed:
            logger.info(f"Job {job.id} ({job.kind}) action token already consumed; skipping duplicate email.")
            return True
        send_action_email(email, subject, path, token)
        if job.locked_by:
            mark_job_dispatched(db, job.id, job.locked_by, {"email": email, "kind": job.kind})
        return True

    elif job.kind == "ai.extraction":
        doc_id_str = job.payload.get("document_id")
        if not doc_id_str:
            raise ValueError(f"Job {job.id} payload missing required 'document_id'")
        from app.modules.requirements.models import Document
        from app.modules.requirements.service import run_extraction_for_document
        doc_id = uuid.UUID(doc_id_str)
        doc = db.get(Document, doc_id)
        if not doc:
            raise ValueError(f"Document {doc_id} not found")
        mode = job.payload.get("mode", "heuristic")
        provider = job.payload.get("provider")
        model = job.payload.get("model")
        authorized = job.payload.get("authorized", False)
        criteria, meta = run_extraction_for_document(
            db=db,
            document=doc,
            mode=mode,
            provider=provider,
            model=model,
            authorized=authorized
        )
        logger.info(f"Worker AI extraction completed for doc {doc_id}: {len(criteria)} criteria (provider: {meta.get('provider')})")
        return True

    else:
        logger.warning(f"Unrecognized job kind '{job.kind}' for job {job.id}")
        return True

def _start_lease_heartbeat(job_id: uuid.UUID, worker_id: str, lease_seconds: int) -> tuple[threading.Event, threading.Thread]:
    stop_event = threading.Event()
    interval = max(1.0, lease_seconds / 3.0)

    def _beat() -> None:
        while not stop_event.wait(interval):
            try:
                with Session(engine) as hb_db:
                    renewed = renew_job_lease(hb_db, job_id, worker_id, lease_seconds=lease_seconds)
                    if not renewed:
                        break
            except Exception as exc:
                logger.warning(f"Lease heartbeat error for job {job_id}: {exc}")

    t = threading.Thread(target=_beat, name=f"lease-hb-{job_id}", daemon=True)
    t.start()
    return stop_event, t


def _execute_claimed_job(db: Session, job, worker_id: str, lease_seconds: int) -> Optional[uuid.UUID]:
    if not job:
        return None

    stop_hb, hb_thread = _start_lease_heartbeat(job.id, worker_id, lease_seconds)
    try:
        process_single_job(db, job)
        stop_hb.set()
        hb_thread.join(timeout=2.0)
        completed = complete_job(db, job.id, worker_id=worker_id)
        if completed:
            logger.info(f"Job {job.id} ({job.kind}) completed successfully.")
        else:
            logger.warning(f"Job {job.id} lost lease ownership before completion; skipped state overwrite.")
        return job.id
    except Exception as e:
        stop_hb.set()
        hb_thread.join(timeout=2.0)
        logger.error(f"Job {job.id} failed with error: {e}", exc_info=True)
        fail_job(db, job.id, str(e), backoff_seconds=15, worker_id=worker_id)
        return job.id


def run_worker_iteration(db: Session, worker_id: str, lease_seconds: int = 120) -> Optional[uuid.UUID]:
    """
    Attempts to claim and process one job from the outbox.
    Maintains a background lease heartbeat during long-running jobs so live AI/email
    work cannot be prematurely reclaimed by another worker before completion.
    """
    job = claim_next_job(db, worker_id=worker_id, lease_seconds=lease_seconds)
    return _execute_claimed_job(db, job, worker_id=worker_id, lease_seconds=lease_seconds)


def run_specific_job(db: Session, job_id: uuid.UUID, worker_id: str, lease_seconds: int = 180) -> Optional[uuid.UUID]:
    """Claim and execute one explicit JobOutbox ID (used by serverless background/fallback execution)."""
    job = claim_job_by_id(db, job_id=job_id, worker_id=worker_id, lease_seconds=lease_seconds)
    return _execute_claimed_job(db, job, worker_id=worker_id, lease_seconds=lease_seconds)

def run_loop(poll_interval: float = 2.0, max_iterations: Optional[int] = None):
    worker_id = f"worker-{uuid.uuid4().hex[:8]}"
    logger.info(f"Starting AcceptIQ background worker (ID: {worker_id})")

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    iterations = 0
    while not _SHUTDOWN:
        if max_iterations is not None and iterations >= max_iterations:
            break

        try:
            with Session(engine) as db:
                processed_id = run_worker_iteration(db, worker_id=worker_id)
                if not processed_id:
                    time.sleep(poll_interval)
        except Exception as e:
            logger.error(f"Worker iteration encountered unexpected error: {e}", exc_info=True)
            time.sleep(poll_interval)

        iterations += 1

    logger.info("Worker process terminated gracefully.")

if __name__ == "__main__":
    run_loop()
