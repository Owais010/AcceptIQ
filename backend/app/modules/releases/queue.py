import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any
from sqlalchemy import text
from sqlmodel import Session, select
from app.modules.releases.models import JobOutbox, utc_now

def enqueue_job(
    db: Session,
    kind: str,
    idempotency_key: str,
    payload: Dict[str, Any]
) -> JobOutbox:
    existing = db.exec(select(JobOutbox).where(JobOutbox.idempotency_key == idempotency_key)).first()
    if existing:
        return existing

    job = JobOutbox(
        kind=kind,
        idempotency_key=idempotency_key,
        payload=payload,
        status="queued",
        attempts=0,
        max_attempts=5,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job

def _lock_and_claim_job(
    db: Session,
    job_id: uuid.UUID,
    worker_id: str,
    lease_seconds: int = 60,
) -> Optional[JobOutbox]:
    now = utc_now()
    lease_deadline = now + timedelta(seconds=lease_seconds)
    job = db.get(JobOutbox, job_id)
    if not job:
        return None
    job.status = "running"
    job.locked_by = worker_id
    job.lease_until = lease_deadline
    job.attempts += 1
    job.updated_at = now
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def claim_next_job(
    db: Session,
    worker_id: str,
    lease_seconds: int = 60
) -> Optional[JobOutbox]:
    now = utc_now()

    # Postgres SKIP LOCKED claim
    is_sqlite = db.bind.dialect.name == "sqlite" if db.bind else False
    for_update_clause = "" if is_sqlite else "FOR UPDATE SKIP LOCKED"
    query = text(f"""
        SELECT id FROM joboutbox
        WHERE (status = 'queued' OR (status IN ('running', 'retrying') AND (lease_until IS NULL OR lease_until < :now)))
          AND attempts < max_attempts
        ORDER BY created_at ASC
        {for_update_clause}
        LIMIT 1
    """)
    result = db.execute(query, {"now": now}).fetchone()
    if not result:
        return None

    job_id = result[0]
    if isinstance(job_id, str):
        job_id = uuid.UUID(job_id)
    return _lock_and_claim_job(db, job_id, worker_id, lease_seconds)


def claim_job_by_id(
    db: Session,
    job_id: uuid.UUID,
    worker_id: str,
    lease_seconds: int = 120,
) -> Optional[JobOutbox]:
    """Atomically claim a specific JobOutbox entry when eligible."""
    now = utc_now()
    is_sqlite = db.bind.dialect.name == "sqlite" if db.bind else False
    for_update_clause = "" if is_sqlite else "FOR UPDATE SKIP LOCKED"
    query = text(f"""
        SELECT id FROM joboutbox
        WHERE id = :job_id
          AND (status = 'queued' OR (status IN ('running', 'retrying') AND (lease_until IS NULL OR lease_until < :now)))
          AND attempts < max_attempts
        {for_update_clause}
        LIMIT 1
    """)
    result = db.execute(query, {"job_id": job_id if not is_sqlite else job_id.hex, "now": now}).fetchone()
    if not result:
        return None
    return _lock_and_claim_job(db, job_id, worker_id, lease_seconds)

def renew_job_lease(
    db: Session,
    job_id: uuid.UUID,
    worker_id: str,
    lease_seconds: int = 120
) -> bool:
    """Extends lease_until for a still-running job ONLY if owned by worker_id."""
    now = utc_now()
    job = db.exec(
        select(JobOutbox)
        .where(JobOutbox.id == job_id)
        .with_for_update()
    ).first()
    if not job or job.status != "running" or job.locked_by != worker_id:
        return False
    job.lease_until = now + timedelta(seconds=lease_seconds)
    job.updated_at = now
    db.add(job)
    db.commit()
    return True


def mark_job_dispatched(
    db: Session,
    job_id: uuid.UUID,
    worker_id: str,
    receipt: Dict[str, Any]
) -> None:
    """Persist external dispatch receipt immediately in payload before job completion."""
    job = db.get(JobOutbox, job_id)
    if job and (job.locked_by is None or job.locked_by == worker_id):
        payload = dict(job.payload or {})
        payload["external_dispatched"] = True
        payload["dispatch_receipt"] = receipt
        payload["dispatched_at"] = utc_now().isoformat()
        job.payload = payload
        job.updated_at = utc_now()
        db.add(job)
        db.commit()


def complete_job(db: Session, job_id: uuid.UUID, worker_id: Optional[str] = None) -> bool:
    job = db.exec(
        select(JobOutbox).where(JobOutbox.id == job_id).with_for_update()
    ).first()
    if not job:
        return False
    if worker_id is not None and job.locked_by and job.locked_by != worker_id:
        # Lease was already reclaimed by another worker; refuse to overwrite.
        return False
    job.status = "succeeded"
    job.lease_until = None
    job.locked_by = None
    job.updated_at = utc_now()
    db.add(job)
    db.commit()
    return True


def fail_job(
    db: Session,
    job_id: uuid.UUID,
    error_message: str,
    backoff_seconds: int = 15,
    worker_id: Optional[str] = None,
) -> bool:
    job = db.exec(
        select(JobOutbox).where(JobOutbox.id == job_id).with_for_update()
    ).first()
    if not job:
        return False
    if worker_id is not None and job.locked_by and job.locked_by != worker_id:
        return False
    now = utc_now()
    job.last_error = str(error_message)[:1000]
    if job.attempts >= job.max_attempts:
        job.status = "dead_letter"
        job.lease_until = None
    else:
        job.status = "retrying"
        computed_backoff = min(3600, backoff_seconds * (2 ** max(0, job.attempts - 1)))
        job.lease_until = now + timedelta(seconds=computed_backoff)
    job.locked_by = None
    job.updated_at = now
    db.add(job)
    db.commit()
    return True
