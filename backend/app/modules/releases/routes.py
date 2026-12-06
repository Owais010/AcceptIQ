import os
import hmac
import hashlib
import uuid
from typing import List, Optional, Dict, Any, Literal
from fastapi import APIRouter, HTTPException, Query, Request, Header
from pydantic import BaseModel, Field
from sqlmodel import select
from app.models import User
from app.core.config import settings
from app.modules.organizations.service import Actor, DB, project_access, audit
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.releases.service import (
    ingest_deployment_event,
    generate_checklist_for_awaiting_release,
    publish_checklist_version,
    activate_checklist_item_rule,
    create_assignment,
    update_assignment_status,
    calculate_release_metrics
)
from app.modules.organizations.models import Project, Organization
from app.modules.organizations.policy import (
    ASSURANCE_TIER_RANK,
    effective_minimum_for_item,
    get_organization_uat_policy,
)
from app.modules.releases.governance import (
    rule_digest,
    rule_validation_errors,
    review_rule,
    update_rule_draft,
    revise_checklist,
    resolve_proposed_assurance_level,
    batch_resolve_proposed_assurance_levels,
)
from app.modules.requirements.models import DocumentVersion
from app.modules.releases.eligibility import eligible_tester, change_assignment

router = APIRouter(prefix="", tags=["releases"])

class DeploymentEventInput(BaseModel):
    event_id: str = Field(min_length=3, max_length=150)
    project_key: str = Field(min_length=2, max_length=20)
    build_id: str = Field(min_length=1, max_length=100)
    commit_sha: str = Field(default="", max_length=100)
    environment: str = Field(default="staging", max_length=50)
    source: str = Field(default="github-actions", max_length=100)

class ManualRegisterInput(BaseModel):
    build_id: str = Field(min_length=1, max_length=100)
    commit_sha: str = Field(default="", max_length=100)
    environment: str = Field(default="staging", max_length=50)

class AssignmentInput(BaseModel):
    item_id: Optional[uuid.UUID] = None
    tester_id: uuid.UUID
    is_required: bool = True

class StatusUpdateInput(BaseModel):
    status: str
    notes: Optional[str] = None

class BlockAssignmentInput(BaseModel):
    category: str = Field(..., description="environment_down | test_data_missing | access_denied | upstream_dependency | spec_ambiguity | other")
    description: str = Field(..., min_length=3, max_length=2000)
    attachments: Optional[List[str]] = None

class ReportFailureInput(BaseModel):
    title: str = Field(..., min_length=3, max_length=255)
    description: str = Field(..., min_length=3, max_length=5000)
    severity: str = Field(default="major", max_length=50)  # critical, major, minor, trivial
    repro_steps: Optional[str] = None
    actual_behavior: Optional[str] = None
    expected_behavior: Optional[str] = None
    session_id: Optional[uuid.UUID] = None

class RuleReviewInput(BaseModel):
    decision: str
    expected_digest: str = Field(min_length=64, max_length=64)
    note: str = Field(default='', max_length=2000)
    confirm_instrumentation: bool = False
    confirm_assurance_reduction: bool = False

class RuleDraftInput(BaseModel):
    expected_digest: str = Field(min_length=64, max_length=64)
    rule: Optional[Dict[str, Any]] = None
    min_assurance_level: Optional[Literal['L1', 'L2', 'L3', 'L4']] = None
    assurance_justification: Optional[str] = Field(default=None, max_length=2000)

class AssuranceLevelInput(BaseModel):
    expected_digest: str = Field(min_length=64, max_length=64)
    min_assurance_level: Literal['L1', 'L2', 'L3', 'L4']
    justification: Optional[str] = Field(default=None, max_length=2000)

@router.post("/integrations/deployments", status_code=200)
async def webhook_deployment(
    request: Request,
    payload: DeploymentEventInput,
    db: DB,
    x_signature: Optional[str] = Header(None)
):
    project = db.exec(select(Project).where(Project.key == payload.project_key)).first()
    if not project:
        raise HTTPException(status_code=404, detail=f"Project with key '{payload.project_key}' not found")

    # Strict Webhook HMAC-SHA256 signature verification
    if not x_signature:
        raise HTTPException(status_code=401, detail="Deployment webhook requires X-Signature header")

    if not project.webhook_secret:
        raise HTTPException(
            status_code=401,
            detail=f"No deployment webhook secret configured for project '{project.key}'. Webhook ingestion requires an explicit project webhook secret."
        )

    candidate_secrets: List[str] = [s.strip() for s in project.webhook_secret.split(",") if s.strip()]
    if not candidate_secrets:
        raise HTTPException(
            status_code=401,
            detail=f"No valid webhook keys found for project '{project.key}'."
        )

    raw_body = await request.body()
    clean_sig = x_signature.strip()
    if clean_sig.startswith("sha256="):
        clean_sig = clean_sig[7:]

    is_valid = False
    for secret in candidate_secrets:
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, clean_sig):
            is_valid = True
            break

    if not is_valid:
        raise HTTPException(status_code=401, detail="Deployment webhook signature verification failed")

    cycle = ingest_deployment_event(
        db=db,
        project_id=project.id,
        event_id=payload.event_id,
        build_id=payload.build_id,
        commit_sha=payload.commit_sha,
        environment=payload.environment,
        source=payload.source
    )
    audit(db, "deployment_ingested", project=project.id, object_id=cycle.id, build_id=cycle.build_id, event_id=payload.event_id)
    db.commit()
    db.refresh(cycle)
    return cycle

@router.post("/projects/{project_id}/releases/register", status_code=201)
def manual_register_release(
    project_id: uuid.UUID,
    payload: ManualRegisterInput,
    actor: Actor,
    db: DB
):
    project = project_access(db, actor, project_id, roles={"pm", "ba"}, admin=True)
    event_id = f"manual-{uuid.uuid4().hex[:12]}"
    cycle = ingest_deployment_event(
        db=db,
        project_id=project.id,
        event_id=event_id,
        build_id=payload.build_id,
        commit_sha=payload.commit_sha,
        environment=payload.environment,
        source="manual-registration"
    )
    audit(db, "release_manually_registered", actor, project=project.id, object_id=cycle.id, build_id=cycle.build_id)
    db.commit()
    db.refresh(cycle)
    return cycle

@router.get("/projects/{project_id}/releases")
def list_releases(
    project_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    project = project_access(db, actor, project_id)
    return db.exec(select(ReleaseCycle).where(ReleaseCycle.project_id == project.id).order_by(ReleaseCycle.created_at.desc())).all()

@router.get("/releases/{release_id}")
def get_release(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id)
    return cycle

@router.get("/releases/{release_id}/checklist")
def get_release_checklist(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id)

    cl_version = db.exec(
        select(ChecklistVersion).where(ChecklistVersion.release_id == release_id).order_by(ChecklistVersion.version_number.desc())
    ).first()
    if not cl_version:
        return {"version": None, "items": []}

    items = db.exec(select(ChecklistItem).where(ChecklistItem.checklist_version_id == cl_version.id).order_by(ChecklistItem.criterion_key)).all()
    project = db.get(Project, cycle.project_id)
    org_policy = get_organization_uat_policy(db, project.organization_id) if project else {}
    baseline = db.get(DocumentVersion, cycle.document_version_id) if cycle.document_version_id else None
    sources = {criterion.get('key'): criterion for criterion in (baseline.criteria_snapshot or [])} if baseline else {}
    proposed_levels = batch_resolve_proposed_assurance_levels(db, items)
    enriched_items = []
    for item in items:
        proposed = proposed_levels.get(item.id, 'L4')
        policy_min = effective_minimum_for_item(org_policy, item.is_mandatory)
        is_reduced = ASSURANCE_TIER_RANK.get(item.min_assurance_level, 0) < ASSURANCE_TIER_RANK.get(proposed, 4)
        enriched_items.append({
            **item.model_dump(mode='json'),
            'review_digest': rule_digest(item),
            'proposed_assurance_level': proposed,
            'policy_min_assurance_level': policy_min,
            'is_assurance_reduced': is_reduced,
            'source_requirement': sources.get(item.criterion_key),
            'review_errors': rule_validation_errors(
                item,
                project,
                bool((item.verification_rule or {}).get('instrumentation_confirmed')),
                db=db,
                cycle=cycle,
                proposed_level=proposed,
                org_policy=org_policy,
            ),
        })
    return {"version": cl_version, "items": enriched_items, "organization_policy": org_policy}

@router.post("/releases/{release_id}/checklist/generate")
def generate_release_checklist(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB,
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id, roles={"ba", "pm"}, admin=True)

    bound_cycle, cl_version = generate_checklist_for_awaiting_release(db, release_id, actor.id)
    return {
        "status": "generated",
        "release_status": bound_cycle.status,
        "document_version_id": str(bound_cycle.document_version_id) if bound_cycle.document_version_id else None,
        "checklist_version_id": str(cl_version.id),
    }


@router.post("/releases/{release_id}/checklist/publish")
def publish_checklist(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id, roles={"ba"}, admin=True)

    version = publish_checklist_version(db, release_id, actor.id)
    return version

@router.post("/releases/{release_id}/checklist/items/{item_id}/activate-rule")
def activate_rule_route(
    release_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: RuleReviewInput,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id, roles={"ba", "owner"}, admin=True)
    return review_rule(
        db,
        release_id,
        item_id,
        actor.id,
        payload.decision,
        payload.expected_digest,
        payload.note,
        payload.confirm_instrumentation,
        payload.confirm_assurance_reduction,
    )


@router.put('/releases/{release_id}/checklist/items/{item_id}/rule')
def save_rule_draft(release_id: uuid.UUID, item_id: uuid.UUID, payload: RuleDraftInput, actor: Actor, db: DB):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(404, 'Release cycle not found')
    project_access(db, actor, cycle.project_id, roles={'ba', 'owner'}, admin=True)
    return update_rule_draft(
        db,
        release_id,
        item_id,
        actor.id,
        payload.expected_digest,
        rule=payload.rule,
        min_assurance_level=payload.min_assurance_level,
        assurance_justification=payload.assurance_justification,
    )


@router.put('/releases/{release_id}/checklist/items/{item_id}/assurance')
def update_item_assurance(release_id: uuid.UUID, item_id: uuid.UUID, payload: AssuranceLevelInput, actor: Actor, db: DB):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(404, 'Release cycle not found')
    project_access(db, actor, cycle.project_id, roles={'ba', 'owner'}, admin=True)
    return update_rule_draft(
        db,
        release_id,
        item_id,
        actor.id,
        payload.expected_digest,
        rule=None,
        min_assurance_level=payload.min_assurance_level,
        assurance_justification=payload.justification,
    )


@router.post('/releases/{release_id}/checklist/revisions', status_code=201)
def create_checklist_revision(release_id: uuid.UUID, actor: Actor, db: DB):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle: raise HTTPException(404, 'Release cycle not found')
    project_access(db, actor, cycle.project_id, roles={'ba'}, admin=True)
    return revise_checklist(db, release_id, actor.id)

@router.post("/releases/{release_id}/assignments", status_code=201)
def assign_tester_route(
    release_id: uuid.UUID,
    payload: AssignmentInput,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id, roles={"pm", "ba"}, admin=True)

    if not payload.item_id:
        raise HTTPException(status_code=400, detail="item_id is required")
    assignment = create_assignment(db, release_id, payload.item_id, payload.tester_id, payload.is_required, actor_id=actor.id)
    return assignment

@router.get("/projects/{project_id}/testers")
def list_project_testers(
    project_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    from app.modules.organizations.models import ProjectRole
    from app.models import User
    project = project_access(db, actor, project_id)

    tester_roles = db.exec(
        select(ProjectRole).where(
            ProjectRole.project_id == project.id,
            ProjectRole.role == "tester"
        )
    ).all()
    user_ids = [r.user_id for r in tester_roles]
    if not user_ids:
        return []

    users = db.exec(select(User).where(User.id.in_(user_ids))).all()
    return [{"id": str(u.id), "email": u.email, "full_name": u.full_name, "role": "tester"} for u in users if eligible_tester(db, project.id, u.id)]

@router.delete("/releases/{release_id}/assignments/{assignment_id}", status_code=204)
def remove_assignment(
    release_id: uuid.UUID,
    assignment_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id, roles={"pm", "ba"}, admin=True)

    change_assignment(db, cycle.id, assignment_id, actor.id)

@router.patch("/releases/{release_id}/assignments/{assignment_id}")
def reassign_tester(
    release_id: uuid.UUID,
    assignment_id: uuid.UUID,
    payload: AssignmentInput,
    actor: Actor,
    db: DB
):
    from app.modules.organizations.models import ProjectRole
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id, roles={"pm", "ba"}, admin=True)

    return change_assignment(db, cycle.id, assignment_id, actor.id, payload.tester_id)

@router.get("/releases/{release_id}/assignments")
def list_release_assignments(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id)

    assignments = db.exec(select(Assignment).where(Assignment.release_id == release_id, Assignment.status != "removed")).all()
    return assignments


@router.get('/releases/{release_id}/assignment-history')
def assignment_history(release_id: uuid.UUID, actor: Actor, db: DB):
    """Retrieve historical assignment audit events and retained removed assignments for a release cycle."""
    from app.modules.organizations.models import AuditEvent
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle: raise HTTPException(404, 'Release cycle not found')
    project_access(db, actor, cycle.project_id, roles={'ba','pm','owner'}, admin=True)
    removed = db.exec(select(Assignment).where(Assignment.release_id == cycle.id, Assignment.status == 'removed')).all()
    records = db.exec(select(AuditEvent).where(AuditEvent.project_id == cycle.project_id,
        AuditEvent.action.in_(['tester_assigned','tester.reassigned','tester.unassigned'])).order_by(AuditEvent.created_at)).all()
    return {'removed_assignments': removed,
            'events': [record for record in records if record.details.get('release_id') == str(cycle.id)]}


@router.get('/assignments/{assignment_id}/history')
def single_assignment_history(assignment_id: uuid.UUID, actor: Actor, db: DB):
    """Retrieve full lifecycle and audit events for a single assignment."""
    from app.modules.organizations.models import AuditEvent
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")
    cycle = db.get(ReleaseCycle, assignment.release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id)
    records = db.exec(
        select(AuditEvent).where(
            AuditEvent.project_id == cycle.project_id,
            AuditEvent.object_id == str(assignment_id)
        ).order_by(AuditEvent.created_at)
    ).all()
    return {
        "assignment": assignment,
        "release_id": cycle.id,
        "events": records
    }

@router.get("/my-tests")
def get_my_assigned_tests(
    actor: Actor,
    db: DB,
    organization_id: uuid.UUID | None = None
):
    assignments = db.exec(select(Assignment).where(Assignment.tester_id == actor.id, Assignment.status != "removed")).all()
    if not assignments:
        return []

    item_ids = list({a.item_id for a in assignments})
    release_ids = list({a.release_id for a in assignments})
    items_by_id = {it.id: it for it in db.exec(select(ChecklistItem).where(ChecklistItem.id.in_(item_ids))).all()}
    cycles_by_id = {cy.id: cy for cy in db.exec(select(ReleaseCycle).where(ReleaseCycle.id.in_(release_ids))).all()}

    project_ids = list({cy.project_id for cy in cycles_by_id.values()})
    projects_by_id = {
        p.id: p for p in db.exec(select(Project).where(Project.id.in_(project_ids))).all()
    } if project_ids else {}

    org_ids = list({
        p.organization_id
        for p in projects_by_id.values()
        if not organization_id or p.organization_id == organization_id
    })
    orgs_by_id = {
        o.id: o for o in db.exec(select(Organization).where(Organization.id.in_(org_ids))).all()
    } if org_ids else {}

    results = []
    for a in assignments:
        item = items_by_id.get(a.item_id)
        cycle = cycles_by_id.get(a.release_id)
        project = projects_by_id.get(cycle.project_id) if cycle else None
        if organization_id and project and project.organization_id != organization_id:
            continue
        org = orgs_by_id.get(project.organization_id) if project else None
        results.append({
            "assignment": a,
            "item": item,
            "release": cycle,
            "project": project,
            "organization": org
        })
    return results

@router.put("/assignments/{assignment_id}/status")
def update_my_assignment_status(
    assignment_id: uuid.UUID,
    payload: StatusUpdateInput,
    actor: Actor,
    db: DB
):
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")

    cycle = db.get(ReleaseCycle, assignment.release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    # Scoped tester check & PM bypass prevention:
    # PMs cannot mark another tester's execution as passed
    if assignment.tester_id != actor.id:
        if payload.status == "passed":
            raise HTTPException(
                status_code=403,
                detail="Project managers and administrators cannot mark another tester's execution as passed. Passing status requires genuine tester execution and evidence submission."
            )
        project_access(db, actor, cycle.project_id, roles={"pm"}, admin=True)
    else:
        project_access(db, actor, cycle.project_id, roles={"tester", "pm", "owner"}, admin=True)

    updated = update_assignment_status(db, assignment.id, actor.id, payload.status, payload.notes)
    audit(db, "assignment_status_updated", actor, project=cycle.project_id, object_id=assignment.id, status=payload.status)
    db.commit()
    db.refresh(updated)
    return updated

@router.get("/assignments/{assignment_id}/workspace")
def get_assignment_workspace(
    assignment_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    """Retrieve full execution workspace context for a single assignment."""
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")

    cycle = db.get(ReleaseCycle, assignment.release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project = db.get(Project, cycle.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    project_access(db, actor, project.id)

    item = db.get(ChecklistItem, assignment.item_id)
    org = db.get(Organization, project.organization_id)
    tester = db.get(User, assignment.tester_id)

    from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact
    sessions = db.exec(
        select(ExecutionSession)
        .where(ExecutionSession.assignment_id == assignment.id)
        .order_by(ExecutionSession.started_at.desc())
    ).all()

    active_session = sessions[0] if sessions else None

    from app.modules.issues.models import IssueRecord
    issues = db.exec(
        select(IssueRecord)
        .where(IssueRecord.assignment_id == assignment.id)
        .order_by(IssueRecord.created_at.desc())
    ).all()

    # Get source requirement text if baseline exists
    baseline = db.get(DocumentVersion, cycle.document_version_id) if cycle.document_version_id else None
    source_requirement = None
    if baseline and item and item.criterion_key:
        sources = {criterion.get('key'): criterion for criterion in (baseline.criteria_snapshot or [])}
        source_requirement = sources.get(item.criterion_key)

    res_assignment = assignment.model_dump(mode="json")
    res_item = item.model_dump(mode="json") if item else None
    res_cycle = cycle.model_dump(mode="json") if cycle else None
    res_project = project.model_dump(mode="json") if project else None
    res_org = org.model_dump(mode="json") if org else None
    res_sessions = [s.model_dump(mode="json") for s in sessions]
    res_issues = [i.model_dump(mode="json") for i in issues]

    events_summary = []
    artifacts_summary = []
    if active_session:
        events_summary = db.exec(select(EvidenceEvent).where(EvidenceEvent.session_id == active_session.id)).all()
        artifacts_summary = db.exec(select(EvidenceArtifact).where(EvidenceArtifact.session_id == active_session.id)).all()

    res_events = [e.model_dump(mode="json") for e in events_summary]
    res_artifacts = [a.model_dump(mode="json") for a in artifacts_summary]
    res_active_session = active_session.model_dump(mode="json") if active_session else None
    from app.modules.evidence.pass_policy import pass_eligibility
    pass_gate = pass_eligibility(
        db,
        assignment,
        cycle,
        item,
        actor.id,
        preloaded_session=active_session,
        preloaded_events=events_summary,
        preloaded_artifacts=artifacts_summary,
    )

    return {
        "assignment": res_assignment,
        "item": res_item,
        "release": res_cycle,
        "project": res_project,
        "organization": res_org,
        "tester": {"id": str(tester.id), "email": tester.email, "full_name": tester.full_name} if tester else None,
        "source_requirement": source_requirement,
        "active_session": res_active_session,
        "sessions": res_sessions,
        "issues": res_issues,
        "active_session_events": res_events,
        "active_session_artifacts": res_artifacts,
        "pass_eligibility": pass_gate,
    }

@router.post("/assignments/{assignment_id}/block")
def block_assignment_route(
    assignment_id: uuid.UUID,
    payload: BlockAssignmentInput,
    actor: Actor,
    db: DB
):
    """Mark an assignment as blocked with mandatory category, description, and audit recording."""
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")

    cycle = db.get(ReleaseCycle, assignment.release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    if cycle.status in ("approved", "superseded"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot block an assignment on a {cycle.status} release cycle."
        )

    # Scoped tester check & PM/owner access
    if assignment.tester_id != actor.id:
        project_access(db, actor, cycle.project_id, roles={"pm", "owner"}, admin=True)
    else:
        project_access(db, actor, cycle.project_id, roles={"tester", "pm", "owner"}, admin=True)

    from app.modules.evidence.models import utc_now
    assignment.status = "blocked"
    assignment.notes = f"[{payload.category.upper()}] {payload.description}"
    assignment.updated_at = utc_now()
    db.add(assignment)

    audit(
        db,
        "assignment_blocked",
        actor,
        project=cycle.project_id,
        object_id=assignment.id,
        category=payload.category,
        description=payload.description
    )
    db.commit()
    db.refresh(assignment)
    return assignment

@router.post("/assignments/{assignment_id}/report-failure")
def report_failure_on_assignment(
    assignment_id: uuid.UUID,
    payload: ReportFailureInput,
    actor: Actor,
    db: DB
):
    """Record test failure, transition assignment state, and automatically create defect linked to release and Jira."""
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")

    cycle = db.get(ReleaseCycle, assignment.release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    if cycle.status in ("approved", "superseded"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot report failure on a {cycle.status} release cycle."
        )

    # Scoped tester check & PM/owner access
    if assignment.tester_id != actor.id:
        project_access(db, actor, cycle.project_id, roles={"pm", "owner"}, admin=True)
    else:
        project_access(db, actor, cycle.project_id, roles={"tester", "pm", "owner"}, admin=True)

    from app.modules.evidence.models import ExecutionSession, utc_now
    from app.modules.issues.service import create_issue, sync_issue_to_jira

    now = utc_now()
    assignment.status = "failed"
    assignment.notes = f"Defect reported: {payload.title}. {payload.description}"
    assignment.updated_at = now
    db.add(assignment)

    # A reported failure is a human observation, not a manufactured verified contradiction.
    session = None
    if payload.session_id:
        session = db.get(ExecutionSession, payload.session_id)
        if session and session.assignment_id == assignment.id and session.status == "active":
            from app.modules.evidence.engine import evaluate_session_evidence
            from app.modules.evidence.models import EvidenceEvent, EvidenceArtifact
            item = db.get(ChecklistItem, assignment.item_id)
            events = db.exec(select(EvidenceEvent).where(EvidenceEvent.session_id == session.id)).all()
            artifacts = db.exec(select(EvidenceArtifact).where(EvidenceArtifact.session_id == session.id)).all()
            achieved, status, reason = evaluate_session_evidence(session, item.min_assurance_level,
                item.verification_rule, events, artifacts, tester_attestation='failed')
            session.status = "submitted"
            session.achieved_assurance_level = achieved
            session.verification_status = status
            session.verification_reason = reason
            session.completed_at = now
            db.add(session)

    # Format full defect body
    full_description = f"### Defect Summary\n{payload.description}\n\n"
    if payload.repro_steps:
        full_description += f"### Reproduction Steps\n{payload.repro_steps}\n\n"
    if payload.actual_behavior:
        full_description += f"### Actual Behavior\n{payload.actual_behavior}\n\n"
    if payload.expected_behavior:
        full_description += f"### Expected Behavior\n{payload.expected_behavior}\n"

    issue = create_issue(
        db=db,
        release_id=cycle.id,
        reporter_id=actor.id,
        title=payload.title,
        description=full_description,
        severity=payload.severity,
        item_id=assignment.item_id,
        assignment_id=assignment.id,
        session_id=session.id if session else None
    )

    try:
        sync_issue_to_jira(db, issue.id)
        db.refresh(issue)
    except Exception:
        pass

    db.commit()
    db.refresh(assignment)

    audit(
        db,
        "assignment_failure_reported",
        actor,
        project=cycle.project_id,
        object_id=assignment.id,
        issue_id=issue.id,
        title=payload.title,
        severity=payload.severity
    )
    db.commit()
    db.refresh(assignment)
    db.refresh(issue)
    if session:
        db.refresh(session)
    return {
        "assignment": assignment.model_dump(mode="json") if assignment else None,
        "issue": issue.model_dump(mode="json") if issue else None,
        "session": session.model_dump(mode="json") if session else None
    }

@router.get("/releases/{release_id}/metrics")
def get_release_metrics_route(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    project_access(db, actor, cycle.project_id)
    return calculate_release_metrics(db, release_id)
