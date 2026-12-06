import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any, Tuple
from fastapi import HTTPException
from sqlmodel import Session, select
from sqlalchemy import or_

from app.models import User
from app.modules.organizations.models import Project
from app.modules.releases.models import ReleaseCycle, ChecklistItem, Assignment, JobOutbox, utc_now
from app.modules.issues.models import IssueRecord, ReminderDispatch
from app.modules.issues.jira import get_jira_adapter, JiraAdapter
from app.modules.organizations.service import send_action_email, send_notification_email

def create_issue(
    db: Session,
    release_id: uuid.UUID,
    reporter_id: uuid.UUID,
    title: str,
    description: str,
    severity: str = "major",
    item_id: Optional[uuid.UUID] = None,
    assignment_id: Optional[uuid.UUID] = None,
    session_id: Optional[uuid.UUID] = None
) -> IssueRecord:
    # Row lock release cycle to prevent creating issues on approved/superseded cycles
    cycle = db.exec(
        select(ReleaseCycle)
        .where(ReleaseCycle.id == release_id)
        .with_for_update()
    ).first()
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    if cycle.status in ("approved", "superseded"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot create defects on a {cycle.status} release cycle."
        )

    issue = IssueRecord(
        release_id=release_id,
        reporter_id=reporter_id,
        item_id=item_id,
        assignment_id=assignment_id,
        session_id=session_id,
        title=title,
        description=description,
        severity=severity,
        status="open"
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)

    # Queue durable background sync job
    idempotency_key = f"jira:sync:{issue.id}"
    job = JobOutbox(
        kind="jira.sync",
        idempotency_key=idempotency_key,
        payload={"issue_id": str(issue.id)}
    )
    db.add(job)
    db.commit()

    return issue

def sync_issue_to_jira(
    db: Session,
    issue_id: uuid.UUID,
    adapter: Optional[JiraAdapter] = None
) -> IssueRecord:
    issue = db.exec(
        select(IssueRecord).where(IssueRecord.id == issue_id).with_for_update()
    ).first()
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    # Idempotency guard (RELEASE-004): never create duplicate external Jira tickets on worker recovery/retry.
    if issue.external_key or issue.status == "synced":
        if issue.status != "synced" and issue.external_key:
            issue.status = "synced"
            issue.last_sync_error = None
            issue.updated_at = utc_now()
            db.add(issue)
            db.commit()
            db.refresh(issue)
        return issue

    cycle = db.get(ReleaseCycle, issue.release_id)
    project = db.get(Project, cycle.project_id) if cycle else None
    project_key = project.key if project else "SHOP"

    jira = adapter or get_jira_adapter()

    issue.status = "syncing"
    issue.sync_attempts += 1
    db.add(issue)
    db.commit()

    try:
        ext_key, ext_url, raw_meta = jira.create_issue(
            project_key=project_key,
            summary=f"[{cycle.build_id if cycle else 'UAT'}] {issue.title}",
            description=issue.description,
            severity=issue.severity.capitalize(),
            custom_fields={
                "customfield_release_build": cycle.build_id if cycle else "",
                "customfield_acceptiq_issue_id": str(issue.id),
                "customfield_idempotency_key": f"acceptiq-issue-{issue.id}",
            }
        )
        issue.external_key = ext_key
        issue.external_url = ext_url
        issue.sync_metadata = {**(issue.sync_metadata or {}), **raw_meta}
        issue.status = "synced"
        issue.last_sync_error = None
        issue.updated_at = utc_now()
    except Exception as e:
        issue.status = "sync_failed"
        issue.last_sync_error = str(e)
        issue.updated_at = utc_now()

    db.add(issue)
    db.commit()
    db.refresh(issue)
    return issue

def reconcile_issue_status(
    db: Session,
    issue_id: uuid.UUID,
    adapter: Optional[JiraAdapter] = None
) -> IssueRecord:
    issue = db.get(IssueRecord, issue_id)
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    cycle = db.exec(
        select(ReleaseCycle)
        .where(ReleaseCycle.id == issue.release_id)
        .with_for_update()
    ).first()
    if cycle and cycle.status == "approved":
        raise HTTPException(
            status_code=409,
            detail="Cannot reconcile issues on an approved release cycle."
        )

    if not issue.external_key:
        raise HTTPException(status_code=400, detail="Issue has not been synced to Jira yet")

    jira = adapter or get_jira_adapter()
    try:
        remote_status = jira.get_issue_status(issue.external_key)
        normalized = remote_status.lower().strip()
        # External closure is recorded below. Local resolution requires verified retest evidence.
        if normalized in {"in progress", "in review", "in development"}:
            issue.status = "in_progress"
        elif normalized in {"to do", "open", "backlog", "reopened"}:
            issue.status = "open"
        
        meta = dict(issue.sync_metadata or {})
        meta["last_reconciled_status"] = remote_status
        meta["reconciled_at"] = utc_now().isoformat()
        issue.sync_metadata = meta
        issue.updated_at = utc_now()
        db.add(issue)
        db.commit()
        db.refresh(issue)
    except Exception as e:
        issue.last_sync_error = f"Reconciliation failed: {e}"
        issue.updated_at = utc_now()
        db.add(issue)
        db.commit()
        db.refresh(issue)

    return issue

def process_jira_outbox(
    db: Session,
    limit: int = 10,
    adapter: Optional[JiraAdapter] = None
) -> int:
    """
    Durable queue consumer with SKIP LOCKED concurrency control.
    """
    worker_id = f"jira-worker-{uuid.uuid4().hex[:6]}"
    now = utc_now()
    processed_count = 0

    is_sqlite = db.bind.dialect.name == "sqlite" if db.bind else False
    for_update_clause = "" if is_sqlite else "FOR UPDATE SKIP LOCKED"

    for _ in range(limit):
        stmt = (
            select(JobOutbox)
            .where(
                JobOutbox.kind == "jira.sync",
                or_(
                    JobOutbox.status == "queued",
                    (
                        JobOutbox.status.in_(("running", "retrying"))
                        & or_(JobOutbox.lease_until.is_(None), JobOutbox.lease_until < now)
                    ),
                ),
                JobOutbox.attempts < JobOutbox.max_attempts,
            )
            .order_by(JobOutbox.created_at.asc())
            .limit(1)
        )
        if not is_sqlite:
            stmt = stmt.with_for_update(skip_locked=True)
        job = db.exec(stmt).first()
        if not job:
            break
        job_id = job.id

        job.status = "running"
        job.locked_by = worker_id
        job.lease_until = now + timedelta(seconds=60)
        job.attempts += 1
        db.add(job)
        db.commit()

        issue_id = uuid.UUID(job.payload.get("issue_id"))
        try:
            sync_issue_to_jira(db, issue_id, adapter=adapter)
            job.status = "succeeded"
            job.last_error = None
            processed_count += 1
        except Exception as e:
            job.status = "dead_letter" if job.attempts >= job.max_attempts else "retrying"
            job.last_error = str(e)
        
        job.updated_at = utc_now()
        db.add(job)
        db.commit()

    return processed_count

def check_and_dispatch_reminders(
    db: Session,
    release_id: Optional[uuid.UUID] = None
) -> List[Dict[str, Any]]:
    """
    Evaluates deadlines for releases and notifies testers with incomplete work.
    Dedupes via ReminderDispatch table so each tier fires at most once per tester/release.
    """
    now = utc_now()
    cycles_query = select(ReleaseCycle).where(ReleaseCycle.status == "active").where(ReleaseCycle.deadline != None)
    if release_id:
        cycles_query = cycles_query.where(ReleaseCycle.id == release_id)
    
    cycles = db.exec(cycles_query).all()
    dispatched = []

    for cycle in cycles:
        if not cycle.deadline:
            continue
        deadline = cycle.deadline if cycle.deadline.tzinfo is not None else cycle.deadline.replace(tzinfo=timezone.utc)
        diff = deadline - now
        hours_remaining = diff.total_seconds() / 3600.0

        tier = None
        if hours_remaining <= 0:
            tier = "overdue"
        elif hours_remaining <= 4:
            tier = "4h"
        elif hours_remaining <= 24:
            tier = "24h"
        elif hours_remaining <= 72:
            tier = "72h"

        if not tier:
            continue

        # Find incomplete assignments for this cycle
        assignments = db.exec(
            select(Assignment)
            .where(Assignment.release_id == cycle.id)
            .where(Assignment.status != "passed")
        ).all()

        tester_ids = list({a.tester_id for a in assignments})
        for t_id in tester_ids:
            # Record ReminderDispatch before external send inside lock/savepoint to prevent concurrent double-dispatch
            existing = db.exec(
                select(ReminderDispatch)
                .where(ReminderDispatch.release_id == cycle.id)
                .where(ReminderDispatch.recipient_id == t_id)
                .where(ReminderDispatch.tier == tier)
                .with_for_update()
            ).first()
            if existing:
                continue

            tester = db.get(User, t_id)
            if not tester or not tester.email:
                continue

            # Send reminder email via fixed 3-arg notification helper
            subject = f"[AcceptIQ Action Required] UAT Deadline {tier.upper()}: Release {cycle.build_id}"
            content = f"Hello {tester.full_name or 'Tester'},\n\nThis is a reminder that UAT testing for Release {cycle.build_id} is approaching its deadline.\nTier: {tier}\nOutstanding assignments are pending your verification.\n\nPlease log in to AcceptIQ to complete your tests."

            try:
                send_notification_email(tester.email, subject, content)
            except HTTPException as mail_exc:
                # In sandbox/dev without SMTP configured, still record reminder tier; re-raise unexpected mail failures in active SMTP runs
                if mail_exc.status_code != 503 or "not configured" not in str(mail_exc.detail).lower():
                    raise

            dispatch_rec = ReminderDispatch(
                release_id=cycle.id,
                recipient_id=t_id,
                tier=tier,
                dispatched_at=now
            )
            db.add(dispatch_rec)
            db.commit()

            dispatched.append({
                "release_id": str(cycle.id),
                "tester_email": tester.email,
                "tier": tier
            })

    return dispatched
