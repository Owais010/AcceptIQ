import uuid
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, HTTPException, Query, Depends
from pydantic import BaseModel, Field
from sqlmodel import select

from app.models import User
from app.modules.organizations.service import Actor, DB, project_access, audit
from app.modules.releases.models import ReleaseCycle
from app.modules.issues.models import IssueRecord, ReminderDispatch, utc_now
from app.modules.issues.service import (
    create_issue,
    sync_issue_to_jira,
    process_jira_outbox,
    check_and_dispatch_reminders
)

router = APIRouter(prefix="", tags=["issues"])

class CreateIssueInput(BaseModel):
    title: str = Field(min_length=3, max_length=255)
    description: str = Field(default="")
    severity: str = Field(default="major")
    item_id: Optional[uuid.UUID] = None
    assignment_id: Optional[uuid.UUID] = None
    session_id: Optional[uuid.UUID] = None

@router.post("/releases/{release_id}/issues", status_code=201)
def report_issue(
    release_id: uuid.UUID,
    payload: CreateIssueInput,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project_access(db, actor, cycle.project_id, roles={"tester", "pm", "owner"}, admin=True)

    issue = create_issue(
        db=db,
        release_id=release_id,
        reporter_id=actor.id,
        title=payload.title,
        description=payload.description,
        severity=payload.severity,
        item_id=payload.item_id,
        assignment_id=payload.assignment_id,
        session_id=payload.session_id
    )
    audit(db, "issue_reported", actor, project=cycle.project_id, object_id=issue.id, release_id=release_id)
    db.commit()
    db.refresh(issue)
    return issue

@router.get("/releases/{release_id}/issues")
def list_release_issues(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project_access(db, actor, cycle.project_id)

    return db.exec(
        select(IssueRecord)
        .where(IssueRecord.release_id == release_id)
        .order_by(IssueRecord.created_at.desc())
        .limit(500)
    ).all()

class UpdateIssueInput(BaseModel):
    status: Optional[str] = None
    severity: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None
    retest_assignment_id: Optional[uuid.UUID] = None
    retest_session_id: Optional[uuid.UUID] = None
    retest_notes: Optional[str] = None

@router.get("/issues/{issue_id}")
def get_issue(
    issue_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    issue = db.get(IssueRecord, issue_id)
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    cycle = db.get(ReleaseCycle, issue.release_id)
    if cycle:
        project_access(db, actor, cycle.project_id)

    return issue

@router.patch("/issues/{issue_id}")
def update_issue_route(
    issue_id: uuid.UUID,
    payload: UpdateIssueInput,
    actor: Actor,
    db: DB
):
    issue = db.get(IssueRecord, issue_id)
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    cycle = db.exec(
        select(ReleaseCycle)
        .where(ReleaseCycle.id == issue.release_id)
        .with_for_update()
    ).first()
    if cycle:
        if cycle.status == "approved":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot update issues on an approved release cycle."
            )
        project_access(db, actor, cycle.project_id, roles={"tester", "pm", "owner"}, admin=True)

    if not cycle:
        raise HTTPException(404, "Original release not found")
    resolving = (payload.status or "").lower().strip() in {"resolved", "closed"}
    linking = payload.retest_assignment_id is not None or payload.retest_session_id is not None
    if resolving or linking:
        project_access(db, actor, cycle.project_id, roles={"pm", "owner"}, admin=True)
        from app.modules.evidence.models import ExecutionSession
        from app.modules.evidence.pass_policy import pass_eligibility
        from app.modules.releases.models import Assignment, ChecklistItem, ChecklistVersion
        from app.modules.releases.governance import lock_release
        if not issue.item_id or not payload.retest_assignment_id or not payload.retest_session_id:
            raise HTTPException(422, "Resolution requires the original criterion and a verified corrected-build assignment and session.")
        assignment = db.get(Assignment, payload.retest_assignment_id)
        retest = db.get(ExecutionSession, payload.retest_session_id)
        if not assignment or not retest or retest.assignment_id != assignment.id:
            raise HTTPException(422, "Retest session and assignment must match.")
        newer = lock_release(db, assignment.release_id)
        item = db.get(ChecklistItem, assignment.item_id)
        original = db.get(ChecklistItem, issue.item_id)
        published = db.exec(select(ChecklistVersion).where(ChecklistVersion.release_id == newer.id,
            ChecklistVersion.is_published.is_(True)).order_by(ChecklistVersion.version_number.desc())).first()
        if (newer.project_id != cycle.project_id or newer.environment != cycle.environment
                or newer.build_id == cycle.build_id or newer.created_at <= cycle.created_at
                or not published or not item or item.checklist_version_id != published.id
                or not original or not original.criterion_id or original.criterion_id != item.criterion_id
                or assignment.status != "passed" or retest.status != "submitted"):
            raise HTTPException(422, "Retest must pass the original criterion on a newer build in this project and environment.")
        decision = pass_eligibility(db, assignment, newer, item, assignment.tester_id)
        if not decision["allowed"] or decision["session_id"] != str(retest.id):
            raise HTTPException(422, "Latest retest evidence must verify the corrected outcome.")
    if payload.status:
        issue.status = payload.status.lower().strip()
    if payload.severity:
        issue.severity = payload.severity
    if payload.title:
        issue.title = payload.title
    if payload.description is not None:
        issue.description = payload.description
    if payload.retest_assignment_id or payload.retest_session_id or payload.retest_notes:
        meta = dict(issue.sync_metadata or {})
        retest_meta = dict(meta.get("retest", {}))
        if linking:
            retest_meta.update(retest_release_id=str(newer.id), retest_build_id=newer.build_id, linked_by=str(actor.id))
        if payload.retest_assignment_id:
            retest_meta["retest_assignment_id"] = str(payload.retest_assignment_id)
        if payload.retest_session_id:
            retest_meta["retest_session_id"] = str(payload.retest_session_id)
        if payload.retest_notes:
            retest_meta["retest_notes"] = payload.retest_notes
        retest_meta["retested_at"] = utc_now().isoformat()
        meta["retest"] = retest_meta
        issue.sync_metadata = meta
    issue.updated_at = utc_now()
    db.add(issue)
    from app.modules.requirements.service import record_decision
    record_decision(db, "issue_updated", actor.id, cycle, issue.id, result=issue.status,
                    retest_session_id=str(payload.retest_session_id) if linking else None,
                    retest_build_id=newer.build_id if linking else None)
    db.commit()
    db.refresh(issue)
    return issue

@router.get("/issues/{issue_id}/retest-options")
def retest_options(issue_id: uuid.UUID, actor: Actor, db: DB):
    from app.modules.releases.models import Assignment, ChecklistItem, ChecklistVersion
    from app.modules.evidence.pass_policy import pass_eligibility
    issue = db.get(IssueRecord, issue_id)
    cycle = db.get(ReleaseCycle, issue.release_id) if issue else None
    if not cycle:
        raise HTTPException(404, "Original release not found")
    project_access(db, actor, cycle.project_id, roles={"pm", "owner"}, admin=True)
    original = db.get(ChecklistItem, issue.item_id) if issue.item_id else None
    if not original or not original.criterion_id:
        return []
    rows = db.exec(select(Assignment, ChecklistItem, ReleaseCycle)
        .join(ChecklistItem, ChecklistItem.id == Assignment.item_id)
        .join(ReleaseCycle, ReleaseCycle.id == Assignment.release_id)
        .where(ChecklistItem.criterion_id == original.criterion_id, Assignment.status == "passed",
               ReleaseCycle.project_id == cycle.project_id, ReleaseCycle.environment == cycle.environment,
               ReleaseCycle.build_id != cycle.build_id, ReleaseCycle.created_at > cycle.created_at)
        .order_by(ReleaseCycle.created_at.desc(), Assignment.id)).all()
    options = []
    for assignment, item, newer in rows:
        version = db.exec(select(ChecklistVersion).where(ChecklistVersion.release_id == newer.id,
            ChecklistVersion.is_published.is_(True)).order_by(ChecklistVersion.version_number.desc())).first()
        if not version or version.id != item.checklist_version_id:
            continue
        decision = pass_eligibility(db, assignment, newer, item, assignment.tester_id)
        if decision["allowed"]:
            options.append({"assignment_id": assignment.id, "session_id": decision["session_id"],
                            "build_id": newer.build_id, "criterion": item.criterion_key})
    return options

@router.post("/issues/{issue_id}/sync")
def trigger_issue_sync(
    issue_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    issue = db.get(IssueRecord, issue_id)
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    cycle = db.get(ReleaseCycle, issue.release_id)
    if cycle:
        project_access(db, actor, cycle.project_id, roles={"tester", "pm", "owner"}, admin=True)

    issue = sync_issue_to_jira(db, issue_id)
    audit(db, "issue_synced_jira", actor, project=cycle.project_id if cycle else None, object_id=issue.id, external_key=issue.external_key)
    db.commit()
    db.refresh(issue)
    return issue

@router.post("/releases/{release_id}/reminders/trigger")
def trigger_reminders(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project_access(db, actor, cycle.project_id, roles={"pm", "owner"}, admin=True)

    dispatched = check_and_dispatch_reminders(db, release_id=release_id)
    audit(db, "reminders_evaluated", actor, project=cycle.project_id, release_id=release_id, count=len(dispatched))
    db.commit()
    return {"status": "ok", "dispatched_count": len(dispatched), "dispatched": dispatched}

@router.get("/releases/{release_id}/reminders")
def list_reminders(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project_access(db, actor, cycle.project_id)

    return db.exec(
        select(ReminderDispatch)
        .where(ReminderDispatch.release_id == release_id)
        .order_by(ReminderDispatch.dispatched_at.desc())
    ).all()
