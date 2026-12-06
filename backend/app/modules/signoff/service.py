import os
import uuid
from pathlib import Path
from typing import Optional, Dict, Any, Tuple
from fastapi import HTTPException
from sqlmodel import Session, select

from app.models import User
from app.modules.organizations.models import Project, ProjectRole
from app.modules.organizations.service import audit
from app.modules.releases.models import ReleaseCycle, utc_now
from app.modules.signoff.models import ApprovalRecord
from app.modules.signoff.engine import evaluate_readiness_gate
from app.modules.signoff.report import generate_canonical_json_audit, generate_audit_pdf
from app.core.config import settings
from app.core.storage import BUCKET_REPORTS, get_tenant_storage_path, storage

def get_reports_dir() -> Path:
    return settings.get_reports_storage_dir()

REPORTS_DIR = settings.get_reports_storage_dir()

def ensure_reports_dir():
    get_reports_dir().mkdir(parents=True, exist_ok=True)

def verify_business_owner_role(db: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """
    Strictly verifies user has the explicit 'owner' role for the target project.
    Administrators, PMs, BAs, Testers, and Observers are strictly rejected.
    """
    owner_role = db.exec(
        select(ProjectRole)
        .where(ProjectRole.project_id == project_id)
        .where(ProjectRole.user_id == user_id)
        .where(ProjectRole.role == "owner")
    ).first()
    if not owner_role:
        raise HTTPException(
            status_code=403,
            detail="Only an assigned Business Owner for this project can authorize or reject releases. Organization administrators, PMs, and testers do not have sign-off authority."
        )

def sign_off_release(
    db: Session,
    release_id: uuid.UUID,
    user_id: uuid.UUID,
    statement: str
) -> ApprovalRecord:
    # 1. Lock release cycle row for update to ensure concurrency safety
    cycle = db.exec(
        select(ReleaseCycle)
        .where(ReleaseCycle.id == release_id)
        .with_for_update()
    ).first()
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    # 2. Strict Business Owner Role Enforcement
    verify_business_owner_role(db, cycle.project_id, user_id)

    # 3. Idempotent check: if already approved, return latest approval
    if cycle.status == "approved":
        existing_approval = db.exec(
            select(ApprovalRecord)
            .where(ApprovalRecord.release_id == cycle.id)
            .where(ApprovalRecord.action == "approved")
            .order_by(ApprovalRecord.version.desc())
        ).first()
        if existing_approval:
            return existing_approval

    if cycle.status == "superseded":
        raise HTTPException(
            status_code=409,
            detail="This release cycle has been superseded by a newer deployment and cannot be approved."
        )

    if cycle.status == "rejected":
        raise HTTPException(
            status_code=409,
            detail="This release cycle has been marked as rejected. A new build version must be deployed to restart acceptance."
        )

    # 4. Evaluate readiness gate under active transaction lock
    is_ready, blockers, metrics = evaluate_readiness_gate(db, release_id)
    if not is_ready:
        blockers_str = "; ".join(blockers)
        audit(
            db,
            "readiness_blocked",
            actor=db.get(User, user_id),
            project=cycle.project_id,
            object_id=release_id,
            build_id=cycle.build_id,
            reason=blockers_str,
        )
        db.commit()
        raise HTTPException(status_code=400, detail=f"Readiness gate failed: {blockers_str}")

    ensure_reports_dir()

    # Determine next approval record version
    latest_rec = db.exec(
        select(ApprovalRecord)
        .where(ApprovalRecord.release_id == cycle.id)
        .order_by(ApprovalRecord.version.desc())
    ).first()
    next_version = (latest_rec.version + 1) if latest_rec else 1

    approval_id = uuid.uuid4()
    approval = ApprovalRecord(
        id=approval_id,
        release_id=cycle.id,
        approver_id=user_id,
        action="approved",
        statement=statement,
        canonical_digest="",
        report_path=None,
        version=next_version,
        metrics_snapshot=metrics
    )
    db.add(approval)
    db.flush()

    # Generate canonical JSON audit and PDF certificate
    canonical_data, digest, json_bytes = generate_canonical_json_audit(db, cycle.id, approval)
    pdf_bytes = generate_audit_pdf(db, cycle.id, approval, digest)

    # Save versioned immutable files (never overwrite previous versioned reports)
    v_json_filename = f"release_{cycle.id}_v{next_version}_{approval_id.hex[:8]}_audit.json"
    v_pdf_filename = f"release_{cycle.id}_v{next_version}_{approval_id.hex[:8]}_certificate.pdf"

    v_json_path = get_reports_dir() / v_json_filename
    v_pdf_path = get_reports_dir() / v_pdf_filename

    with open(v_json_path, "wb") as f:
        f.write(json_bytes)
    with open(v_pdf_path, "wb") as f:
        f.write(pdf_bytes)

    # Also update standard latest pointers for frontend downloads
    latest_json_path = get_reports_dir() / f"release_{cycle.id}_audit.json"
    latest_pdf_path = get_reports_dir() / f"release_{cycle.id}_certificate.pdf"
    with open(latest_json_path, "wb") as f:
        f.write(json_bytes)
    with open(latest_pdf_path, "wb") as f:
        f.write(pdf_bytes)

    # Tenant-scoped Supabase Storage upload
    proj = db.get(Project, cycle.project_id)
    org_id = str(proj.organization_id) if proj else "global"
    tenant_json_path = get_tenant_storage_path(
        org_id, str(cycle.project_id), f"release_{cycle.id}", v_json_filename
    )
    tenant_pdf_path = get_tenant_storage_path(
        org_id, str(cycle.project_id), f"release_{cycle.id}", v_pdf_filename
    )
    persisted_json_path = storage.upload_file(BUCKET_REPORTS, tenant_json_path, json_bytes, "application/json")
    persisted_pdf_path = storage.upload_file(BUCKET_REPORTS, tenant_pdf_path, pdf_bytes, "application/pdf")

    approval.canonical_digest = digest
    approval.report_path = persisted_pdf_path if persisted_pdf_path.startswith("supabase://") else str(v_pdf_path)
    cycle.status = "approved"
    cycle.updated_at = utc_now()

    db.add(approval)
    db.add(cycle)
    owner_actor = db.get(User, user_id)
    audit(
        db,
        "readiness_evaluated",
        actor=owner_actor,
        project=cycle.project_id,
        object_id=cycle.id,
        build_id=cycle.build_id,
        result="ready",
    )
    audit(
        db,
        "release.signed_off",
        actor=owner_actor,
        project=cycle.project_id,
        object_id=approval.id,
        build_id=cycle.build_id,
        digest=digest,
        version=approval.version
    )
    audit(
        db,
        "report_generated",
        actor=owner_actor,
        project=cycle.project_id,
        object_id=approval.id,
        build_id=cycle.build_id,
        digest=digest,
        version=approval.version,
    )
    db.commit()
    db.refresh(approval)
    db.refresh(cycle)

    return approval

def reject_release(
    db: Session,
    release_id: uuid.UUID,
    user_id: uuid.UUID,
    reason: str
) -> ApprovalRecord:
    # 1. Lock release cycle row for update
    cycle = db.exec(
        select(ReleaseCycle)
        .where(ReleaseCycle.id == release_id)
        .with_for_update()
    ).first()
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    # 2. Strict Business Owner Role Enforcement
    verify_business_owner_role(db, cycle.project_id, user_id)

    if cycle.status == "approved":
        raise HTTPException(
            status_code=409,
            detail="Cannot reject a release that has already been authorized and approved."
        )

    if cycle.status == "superseded":
        raise HTTPException(
            status_code=409,
            detail="Cannot reject a release that has been superseded by a newer deployment."
        )

    latest_rec = db.exec(
        select(ApprovalRecord)
        .where(ApprovalRecord.release_id == cycle.id)
        .order_by(ApprovalRecord.version.desc())
    ).first()
    next_version = (latest_rec.version + 1) if latest_rec else 1

    approval = ApprovalRecord(
        release_id=cycle.id,
        approver_id=user_id,
        action="rejected",
        statement=reason,
        canonical_digest="",
        report_path=None,
        version=next_version,
        metrics_snapshot=None
    )
    cycle.status = "rejected"
    cycle.updated_at = utc_now()

    db.add(approval)
    db.add(cycle)
    audit(
        db,
        "release.rejected",
        actor=db.get(User, user_id),
        project=cycle.project_id,
        object_id=approval.id,
        build_id=cycle.build_id,
        reason=reason,
        version=approval.version
    )
    db.commit()
    db.refresh(approval)
    db.refresh(cycle)

    return approval
