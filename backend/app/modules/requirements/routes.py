import uuid
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, BackgroundTasks, UploadFile, File, Form, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlmodel import select
from app.models import User
from app.core.config import settings
from app.core.storage import BUCKET_DOCUMENTS, get_tenant_storage_path, storage
from app.modules.organizations.service import Actor, DB, project_access, audit, rate_limit
from app.modules.requirements.parser import MAX_FILE_SIZE
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.releases.models import JobOutbox
from app.modules.releases.queue import enqueue_job
from app.modules.requirements.quota import get_quota_status
from app.modules.requirements.service import (
    save_uploaded_document,
    finalize_signed_uploaded_document,
    run_extraction_for_document,
    update_criterion_review,
    approve_document_version,
    calculate_requirement_coverage,
    is_document_locked,
    require_editable_document,
    create_document_revision,
)

router = APIRouter(prefix="", tags=["requirements"])

class CriterionUpdateInput(BaseModel):
    title: Optional[str] = None
    criterion_text: Optional[str] = None
    is_mandatory: Optional[bool] = None
    ambiguity: Optional[str] = None
    missing_details: Optional[str] = None
    status: Optional[str] = None
    review_note: str = Field(default='', max_length=2000)
    resolution_disposition: Optional[str] = Field(default=None, max_length=50)

class CriterionCreateInput(BaseModel):
    key: str = Field(min_length=2, max_length=50)
    title: str = Field(min_length=2, max_length=255)
    criterion_text: str = Field(min_length=5)
    source_location: str = Field(default="Manual entry")
    source_excerpt: str = Field(default="")
    is_mandatory: bool = True
    ambiguity: str = "clear"
    missing_details: Optional[str] = None

@router.post("/projects/{project_id}/documents/upload", status_code=201)
async def upload_document(
    project_id: uuid.UUID,
    request: Request,
    actor: Actor,
    db: DB,
    file: UploadFile = File(...),
):
    project = project_access(db, actor, project_id, roles={"ba", "pm"}, admin=True)
    rate_limit(request, f"doc_upload:{project.id}", limit=20, seconds=60)
    content = await file.read(MAX_FILE_SIZE + 1)
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail=f"Document size exceeds maximum allowed bound of {MAX_FILE_SIZE // (1024 * 1024)}MB")
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    doc = save_uploaded_document(
        db=db,
        project_id=project.id,
        filename=file.filename or "uploaded_document",
        content_type=file.content_type or "application/octet-stream",
        file_bytes=content
    )
    audit(db, "document_uploaded", actor, project=project.id, object_id=doc.id, filename=doc.filename, sha256=doc.sha256)
    db.commit()
    db.refresh(doc)
    return doc


class SignedUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="application/octet-stream", max_length=120)


class SignedUploadCompleteRequest(BaseModel):
    document_id: uuid.UUID
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="application/octet-stream", max_length=120)
    storage_path: str = Field(min_length=10, max_length=1000)


@router.post("/projects/{project_id}/documents/signed-upload")
def create_document_signed_upload(
    project_id: uuid.UUID,
    payload: SignedUploadRequest,
    request: Request,
    actor: Actor,
    db: DB,
):
    project = project_access(db, actor, project_id, roles={"ba", "pm"}, admin=True)
    rate_limit(request, f"doc_upload:{project.id}", limit=20, seconds=60)
    if not storage.is_supabase_enabled:
        raise HTTPException(status_code=501, detail="Direct signed storage upload requires Supabase Storage.")
    doc_id = uuid.uuid4()
    tenant_path = get_tenant_storage_path(str(project.organization_id), str(project.id), str(doc_id), payload.filename)
    signed = storage.create_signed_upload_url(BUCKET_DOCUMENTS, tenant_path)
    if not signed:
        raise HTTPException(status_code=502, detail="Failed to issue direct signed upload URL.")
    return {"document_id": str(doc_id), **signed}


@router.post("/projects/{project_id}/documents/complete-upload", status_code=201)
def complete_document_signed_upload(
    project_id: uuid.UUID,
    payload: SignedUploadCompleteRequest,
    actor: Actor,
    db: DB,
):
    project = project_access(db, actor, project_id, roles={"ba", "pm"}, admin=True)
    doc = finalize_signed_uploaded_document(
        db=db,
        project_id=project.id,
        doc_id=payload.document_id,
        filename=payload.filename,
        content_type=payload.content_type,
        storage_path=payload.storage_path,
    )
    audit(db, "document_uploaded", actor, project=project.id, object_id=doc.id, filename=doc.filename, sha256=doc.sha256)
    db.commit()
    db.refresh(doc)
    return doc

@router.get("/projects/{project_id}/documents")
def list_documents(
    project_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    project = project_access(db, actor, project_id, hide_if_unauthorized=True)
    return db.exec(select(Document).where(Document.project_id == project.id).order_by(Document.created_at.desc())).all()

@router.get("/projects/{project_id}/documents/{document_id}")
def get_document(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    project = project_access(db, actor, project_id)
    doc = db.get(Document, document_id)
    if not doc or doc.project_id != project.id:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc

class AuthorizeAIInput(BaseModel):
    authorized: bool = True

@router.post("/projects/{project_id}/documents/{document_id}/extract")
def extract_document_criteria(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    request: Request,
    actor: Actor,
    db: DB,
    response: Response,
    mode: str = Query(default="heuristic", pattern="^(fixture|live|heuristic)$"),
    provider: Optional[str] = Query(default=None),
    model: Optional[str] = Query(default=None),
    authorize_external_ai: bool = Query(default=False),
    replace_drafts: bool = Query(default=False),
):
    project = project_access(db, actor, project_id, roles={"ba", "pm"}, admin=True)
    rate_limit(request, f"ai_extract:{project.id}", limit=15, seconds=60)
    doc = db.get(Document, document_id)
    if not doc or doc.project_id != project.id:
        raise HTTPException(status_code=404, detail="Document not found")

    doc = require_editable_document(db, doc.id, actor.id)

    # External AI Authorization Guard (FUNC-003)
    if mode == "live" and not (getattr(project, "ai_processing_authorized", False) or authorize_external_ai):
        raise HTTPException(
            status_code=403,
            detail="External AI processing is not authorized for this project. An authorized Project Manager or Business Analyst must enable AI authorization in Requirement Studio."
        )

    criteria, meta = run_extraction_for_document(
        db=db,
        document=doc,
        mode=mode,
        provider=provider,
        model=model,
        replace_drafts=replace_drafts,
        authorized=authorize_external_ai
    )

    # Telemetry and provenance metadata in response headers
    response.headers["X-AI-Provider"] = str(meta.get("provider", "heuristic"))
    response.headers["X-AI-Model"] = str(meta.get("model", ""))
    response.headers["X-AI-Mode"] = str(meta.get("mode", mode))
    response.headers["X-AI-Cached"] = str(meta.get("cached", False)).lower()
    for header, key in (("X-AI-Neurons-Consumed", "neurons_consumed"), ("X-AI-Neurons-Estimated", "estimated_neurons"),
                        ("X-AI-Latency-Ms", "latency_ms")):
        if meta.get(key) is not None:
            response.headers[header] = str(meta[key])
    response.headers["X-AI-Chunks-Processed"] = str(meta.get("chunks_processed", 1))

    audit(
        db,
        "criteria_extracted",
        actor,
        project=project.id,
        object_id=doc.id,
        mode=mode,
        provider=meta.get("provider"),
        model=meta.get("model"),
        cached=meta.get("cached", False),
        count=len(criteria)
    )
    db.commit()
    for c in criteria:
        db.refresh(c)
    return criteria

def _run_serverless_outbox_job(job_id: uuid.UUID) -> None:
    from sqlmodel import Session
    from app.core.db import engine
    from app.worker import run_specific_job

    with Session(engine) as bg_db:
        run_specific_job(bg_db, job_id=job_id, worker_id=f"vercel-bg-{job_id.hex[:8]}", lease_seconds=180)


@router.post("/projects/{project_id}/documents/{document_id}/extract-async", status_code=202)
def extract_document_criteria_async(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    actor: Actor,
    db: DB,
    background_tasks: BackgroundTasks,
    mode: str = Query(default="heuristic", pattern="^(fixture|live|heuristic)$"),
    provider: Optional[str] = Query(default=None),
    model: Optional[str] = Query(default=None),
    authorize_external_ai: bool = Query(default=False),
):
    project = project_access(db, actor, project_id, roles={"ba", "pm"}, admin=True)
    doc = db.get(Document, document_id)
    if not doc or doc.project_id != project.id:
        raise HTTPException(status_code=404, detail="Document not found")

    doc = require_editable_document(db, doc.id, actor.id)

    # External AI Authorization Guard (FUNC-003)
    if mode == "live" and not (getattr(project, "ai_processing_authorized", False) or authorize_external_ai):
        raise HTTPException(
            status_code=403,
            detail="External AI processing is not authorized for this project. An authorized Project Manager or Business Analyst must enable AI authorization in Requirement Studio."
        )

    job = enqueue_job(
        db=db,
        kind="ai.extraction",
        idempotency_key=f"extract:{doc.id}:{mode}:{provider or 'default'}",
        payload={
            "document_id": str(doc.id),
            "project_id": str(project.id),
            "mode": mode,
            "provider": provider,
            "model": model,
            "authorized": authorize_external_ai or getattr(project, "ai_processing_authorized", False)
        }
    )
    audit(db, "ai.extraction_enqueued", actor, project=project.id, object_id=doc.id, job_id=str(job.id))
    db.commit()
    if settings.IS_SERVERLESS:
        background_tasks.add_task(_run_serverless_outbox_job, job.id)
    return {"message": "AI extraction enqueued for background worker processing", "job_id": str(job.id), "status": "queued"}

@router.get("/projects/{project_id}/documents/{document_id}/extraction-status/{job_id}")
def get_extraction_job_status(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    job_id: uuid.UUID,
    actor: Actor,
    db: DB
) -> Dict[str, Any]:
    project = project_access(db, actor, project_id)
    doc = db.get(Document, document_id)
    if not doc or doc.project_id != project.id:
        raise HTTPException(status_code=404, detail="Document not found")

    job = db.get(JobOutbox, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Extraction job not found")

    if settings.IS_SERVERLESS and job.status == "queued":
        from app.worker import run_specific_job
        run_specific_job(db, job_id=job.id, worker_id=f"vercel-poll-{job.id.hex[:8]}", lease_seconds=180)
        db.refresh(job)

    progress_map = {
        "queued": "Queued in background processing queue — waiting for worker",
        "running": "Processing document with AI extraction model",
        "succeeded": "Extraction completed successfully — acceptance criteria generated",
        "retrying": f"Temporary error encountered — retrying (attempt {job.attempts}/{job.max_attempts})",
        "dead_letter": "Extraction failed after maximum retry attempts"
    }

    quota_exhausted = False
    if job.last_error and ("quota" in job.last_error.lower() or "429" in job.last_error or "limit" in job.last_error.lower()):
        quota_exhausted = True

    return {
        "job_id": str(job.id),
        "document_id": str(doc.id),
        "status": job.status,
        "progress_info": progress_map.get(job.status, f"Status: {job.status}"),
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "last_error": job.last_error,
        "quota_exhausted": quota_exhausted,
        "can_retry": job.status in ("dead_letter", "retrying"),
        "mode": job.payload.get("mode", "heuristic"),
        "provider": job.payload.get("provider") or ("cloudflare" if job.payload.get("mode") == "live" else "heuristic-nlp-engine"),
        "model": job.payload.get("model") or ("@cf/google/gemma-4-26b-a4b-it" if job.payload.get("mode") == "live" else "deterministic-nlp"),
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None
    }

@router.get("/projects/{project_id}/ai-quota")
def get_project_ai_quota(
    project_id: uuid.UUID,
    actor: Actor,
    db: DB
) -> Dict[str, Any]:
    project = project_access(db, actor, project_id)
    quota_info = get_quota_status(db, project.organization_id)
    is_authorized = getattr(project, "ai_processing_authorized", False)
    is_cf_configured = bool(settings.CLOUDFLARE_ACCOUNT_ID and settings.CLOUDFLARE_API_TOKEN)
    return {
        "project_id": str(project.id),
        "organization_id": str(project.organization_id),
        "project_ai_authorized": is_authorized,
        "ai_processing_authorized": is_authorized,
        "primary_provider": {
            "name": "cloudflare",
            "model": settings.CLOUDFLARE_AI_MODEL,
            "configured": is_cf_configured
        },
        "primary_model": settings.CLOUDFLARE_AI_MODEL,
        "alternative_model": settings.CLOUDFLARE_ALTERNATIVE_MODEL,
        "self_hosted_provider": "llamacpp" if settings.LLAMACPP_BASE_URL else "unconfigured",
        "organization": {
            "neurons_consumed": quota_info["org_neurons_used"],
            "neurons_limit": quota_info["org_neurons_limit"],
            "requests_completed": quota_info["org_requests_used"],
            "requests_limit": quota_info["org_requests_limit"],
        },
        "global": {
            "neurons_consumed": quota_info["global_neurons_used"],
            "neurons_limit": quota_info["global_neurons_limit"],
        },
        **quota_info
    }

@router.post("/projects/{project_id}/authorize-ai")
def set_project_ai_authorization(
    project_id: uuid.UUID,
    body: AuthorizeAIInput,
    actor: Actor,
    db: DB
) -> Dict[str, Any]:
    project = project_access(db, actor, project_id, roles={"ba", "pm"}, admin=True)
    project.ai_processing_authorized = body.authorized
    db.add(project)
    action = "ai_processing_authorized" if body.authorized else "ai_processing_revoked"
    audit(db, f"project.{action}", actor, project=project.id, authorized=body.authorized)
    db.commit()
    db.refresh(project)
    return {
        "message": f"External AI processing {'authorized' if body.authorized else 'revoked'} for project",
        "project_id": str(project.id),
        "ai_processing_authorized": project.ai_processing_authorized
    }

@router.get("/projects/{project_id}/documents/{document_id}/criteria")
def list_document_criteria(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    project = project_access(db, actor, project_id)
    doc = db.get(Document, document_id)
    if not doc or doc.project_id != project.id:
        raise HTTPException(status_code=404, detail="Document not found")
    return db.exec(select(AcceptanceCriterion).where(AcceptanceCriterion.document_id == doc.id).order_by(AcceptanceCriterion.key)).all()

@router.post("/projects/{project_id}/documents/{document_id}/criteria", status_code=201)
def create_manual_criterion(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    payload: CriterionCreateInput,
    actor: Actor,
    db: DB
):
    project = project_access(db, actor, project_id, roles={"ba", "pm"}, admin=True)
    doc = db.get(Document, document_id)
    if not doc or doc.project_id != project.id:
        raise HTTPException(status_code=404, detail="Document not found")

    doc = require_editable_document(db, doc.id, actor.id)
    if payload.ambiguity not in {'clear', 'ambiguous', 'contradictory'}:
        raise HTTPException(422, 'Choose clear, ambiguous, or contradictory.')

    crit = AcceptanceCriterion(
        document_id=doc.id,
        project_id=project.id,
        key=payload.key,
        title=payload.title,
        criterion_text=payload.criterion_text,
        source_location=payload.source_location,
        source_excerpt=payload.source_excerpt or payload.criterion_text,
        is_mandatory=payload.is_mandatory,
        ambiguity=payload.ambiguity,
        missing_details=payload.missing_details,
        status="reviewed",
        reviewed_by=actor.id,
    )
    db.add(crit)
    audit(db, "criterion_created", actor, project=project.id, object_id=crit.id, key=crit.key, result='accepted')
    db.commit()
    db.refresh(crit)
    return crit

@router.put("/projects/{project_id}/criteria/{criterion_id}")
def update_criterion(
    project_id: uuid.UUID,
    criterion_id: uuid.UUID,
    payload: CriterionUpdateInput,
    actor: Actor,
    db: DB
):
    project = project_access(db, actor, project_id, roles={"ba", "pm"}, admin=True)
    crit = db.get(AcceptanceCriterion, criterion_id)
    if not crit or crit.project_id != project.id:
        raise HTTPException(status_code=404, detail="Acceptance criterion not found")

    updated = update_criterion_review(db, crit.id, actor.id, payload.model_dump(exclude_unset=True))
    return updated

@router.delete("/projects/{project_id}/criteria/{criterion_id}", status_code=204)
def delete_criterion(
    project_id: uuid.UUID,
    criterion_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    project = project_access(db, actor, project_id, roles={"ba", "pm"}, admin=True)
    crit = db.get(AcceptanceCriterion, criterion_id)
    if not crit or crit.project_id != project.id:
        raise HTTPException(status_code=404, detail="Acceptance criterion not found")

    require_editable_document(db, crit.document_id, actor.id)
    db.refresh(crit)

    key = crit.key
    db.delete(crit)
    audit(db, "criterion_deleted", actor, project=project.id, object_id=criterion_id, key=key, result='accepted')
    db.commit()

@router.post("/projects/{project_id}/documents/{document_id}/approve")
def approve_document(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    # Only BA or Admin can approve requirements
    project = project_access(db, actor, project_id, roles={"ba"}, admin=True)
    doc = db.get(Document, document_id)
    if not doc or doc.project_id != project.id:
        raise HTTPException(status_code=404, detail="Document not found")

    version = approve_document_version(db, doc, actor.id)
    return version


@router.post('/projects/{project_id}/documents/{document_id}/revisions', status_code=201)
def revise_document(project_id: uuid.UUID, document_id: uuid.UUID, actor: Actor, db: DB):
    project = project_access(db, actor, project_id, roles={'ba', 'pm'}, admin=True)
    doc = db.get(Document, document_id)
    if not doc or doc.project_id != project.id:
        raise HTTPException(404, 'Document not found')
    return create_document_revision(db, doc.id, actor.id)

@router.get("/projects/{project_id}/documents/{document_id}/coverage")
def get_coverage(
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    actor: Actor,
    db: DB
):
    project = project_access(db, actor, project_id)
    doc = db.get(Document, document_id)
    if not doc or doc.project_id != project.id:
        raise HTTPException(status_code=404, detail="Document not found")
    return calculate_requirement_coverage(db, doc.id)
