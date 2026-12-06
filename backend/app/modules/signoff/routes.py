import uuid
from typing import Optional, Dict, Any
from pathlib import Path
from fastapi import APIRouter, HTTPException, Depends, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlmodel import select

from app.core.storage import storage
from app.models import User
from app.modules.organizations.service import Actor, DB, project_access, audit, rate_limit
from app.modules.releases.models import ReleaseCycle
from app.modules.signoff.models import ApprovalRecord
from app.modules.signoff.engine import evaluate_readiness_gate
from app.modules.signoff.service import sign_off_release, reject_release, REPORTS_DIR

router = APIRouter(prefix="", tags=["signoff"])

class SignOffInput(BaseModel):
    statement: str = Field(min_length=5, max_length=1000)

class RejectInput(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)

@router.get("/releases/{release_id}/readiness")
def get_readiness_gate(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project_access(db, actor, cycle.project_id)

    is_ready, blockers, metrics = evaluate_readiness_gate(db, release_id)
    return {
        "is_ready": is_ready,
        "blockers": blockers,
        "metrics": metrics
    }

@router.post("/releases/{release_id}/sign-off")
def submit_sign_off(
    release_id: uuid.UUID,
    payload: SignOffInput,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    # Authorize project membership
    project_access(db, actor, cycle.project_id)

    approval = sign_off_release(
        db=db,
        release_id=release_id,
        user_id=actor.id,
        statement=payload.statement
    )
    return approval.model_dump(mode="json") if approval else None

@router.post("/releases/{release_id}/reject")
def submit_rejection(
    release_id: uuid.UUID,
    payload: RejectInput,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project_access(db, actor, cycle.project_id)

    approval = reject_release(
        db=db,
        release_id=release_id,
        user_id=actor.id,
        reason=payload.reason
    )
    return approval.model_dump(mode="json") if approval else None

@router.get("/releases/{release_id}/approval")
def get_approval_status(
    release_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project_access(db, actor, cycle.project_id)

    approval = db.exec(
        select(ApprovalRecord)
        .where(ApprovalRecord.release_id == release_id)
        .order_by(ApprovalRecord.version.desc())
    ).first()
    return approval.model_dump(mode="json") if approval else None

@router.get("/releases/{release_id}/audit-report.json")
def download_audit_json(
    release_id: uuid.UUID,
    request: Request,
    actor: Actor,
    db: DB
):
    rate_limit(request, "report_download", limit=30, seconds=60)
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project_access(db, actor, cycle.project_id)

    json_path = REPORTS_DIR / f"release_{release_id}_audit.json"
    if json_path.is_file():
        return FileResponse(
            path=str(json_path),
            media_type="application/json",
            filename=f"acceptiq_release_{release_id}_audit.json"
        )
    approval = db.exec(
        select(ApprovalRecord)
        .where(ApprovalRecord.release_id == release_id, ApprovalRecord.report_path.is_not(None))
        .order_by(ApprovalRecord.version.desc())
    ).first()
    if approval and approval.report_path and approval.report_path.startswith("supabase://"):
        remote_json_path = approval.report_path.removesuffix("_certificate.pdf") + "_audit.json"
        try:
            content, _ = storage.download_file(remote_json_path)
            return Response(
                content=content,
                media_type="application/json",
                headers={"Content-Disposition": f'attachment; filename="acceptiq_release_{release_id}_audit.json"'},
            )
        except FileNotFoundError:
            pass
    raise HTTPException(status_code=404, detail="Audit report JSON not found for this release.")


@router.get("/releases/{release_id}/audit-report.pdf")
def download_audit_pdf(
    release_id: uuid.UUID,
    request: Request,
    actor: Actor,
    db: DB
):
    rate_limit(request, "report_download", limit=30, seconds=60)
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    project_access(db, actor, cycle.project_id)

    pdf_path = REPORTS_DIR / f"release_{release_id}_certificate.pdf"
    if pdf_path.is_file():
        return FileResponse(
            path=str(pdf_path),
            media_type="application/pdf",
            filename=f"acceptiq_release_{release_id}_certificate.pdf"
        )
    approval = db.exec(
        select(ApprovalRecord)
        .where(ApprovalRecord.release_id == release_id, ApprovalRecord.report_path.is_not(None))
        .order_by(ApprovalRecord.version.desc())
    ).first()
    if approval and approval.report_path and approval.report_path.startswith("supabase://"):
        try:
            content, _ = storage.download_file(approval.report_path)
            return Response(
                content=content,
                media_type="application/pdf",
                headers={"Content-Disposition": f'attachment; filename="acceptiq_release_{release_id}_certificate.pdf"'},
            )
        except FileNotFoundError:
            pass
    raise HTTPException(status_code=404, detail="Audit report PDF certificate not found for this release.")
