import os
import hashlib
import json
import math
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional
from fastapi import HTTPException
from sqlmodel import Session, select
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion, AIExtractionCache, utc_now
from app.modules.requirements.parser import parse_document_content, DocumentParserError
from app.modules.requirements.ai import (
    extract_requirements,
    AIProviderError,
    AIAuthorizationError,
    AIQuotaExhaustedError,
    CriterionExtractionItem,
    RequirementExtractionResult
)
from app.modules.requirements.quota import (
    AIQuotaExhaustedError as LocalBudgetExceeded,
    check_and_reserve_quota,
    commit_quota,
    release_quota,
    get_quota_status
)
from app.modules.organizations.models import Project
from app.core.config import settings
from app.core.storage import BUCKET_DOCUMENTS, get_tenant_storage_path, storage
from app.models import User
from app.modules.organizations.service import audit


def record_decision(db, action, user_id, document, object_id=None, **details):
    audit(db, action, db.get(User, user_id) if user_id else None,
          project=document.project_id, object_id=object_id or document.id, **details)


def reject_decision(db, action, user_id, document, status, reason, object_id=None):
    # No business mutation may survive a denied operation. Persist only its audit.
    project_id, document_id = document.project_id, document.id
    db.rollback()
    audit(db, action, db.get(User, user_id) if user_id else None,
          project=project_id, object_id=object_id or document_id,
          result='rejected', reason=reason)
    db.commit()
    raise HTTPException(status_code=status, detail=reason)


def lock_document(db, document_id):
    # Every writer locks the same parent row, including worker extraction.
    document = db.exec(select(Document).where(Document.id == document_id)
                       .with_for_update().execution_options(populate_existing=True)).first()
    if document is None:
        raise HTTPException(404, 'Document not found')
    return document


def require_editable_document(db, document_id, user_id=None):
    document = lock_document(db, document_id)
    if is_document_locked(db, document_id):
        reject_decision(db, 'baseline_modification_rejected', user_id, document, 409,
                        'Approved requirement baseline is locked and immutable. Create a new document revision.')
    return document

def get_storage_dir() -> Path:
    return settings.get_documents_storage_dir()

STORAGE_DIR = settings.get_documents_storage_dir()

def ensure_storage_dir():
    get_storage_dir().mkdir(parents=True, exist_ok=True)

def _persist_parsed_document(
    db: Session,
    project_id: uuid.UUID,
    doc_id: uuid.UUID,
    filename: str,
    content_type: str,
    file_bytes: bytes,
    storage_path: str,
) -> Document:
    try:
        parsed_info = parse_document_content(filename, file_bytes)
    except DocumentParserError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    doc = Document(
        id=doc_id,
        project_id=project_id,
        filename=filename,
        content_type=content_type,
        file_size=len(file_bytes),
        sha256=parsed_info["sha256"],
        storage_path=storage_path,
        status="parsed",
        parser_version=parsed_info["parser_version"],
        page_count=parsed_info["page_count"],
        extracted_text=parsed_info["text"],
        provenance_map=parsed_info["provenance"],
        security_flags=parsed_info["security_flags"],
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return doc


def save_uploaded_document(
    db: Session,
    project_id: uuid.UUID,
    filename: str,
    content_type: str,
    file_bytes: bytes
) -> Document:
    try:
        parse_document_content(filename, file_bytes)
    except DocumentParserError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    ensure_storage_dir()
    doc_id = uuid.uuid4()
    safe_filename = f"{doc_id}_{Path(filename).name}"
    local_path = str(get_storage_dir() / safe_filename)

    with open(local_path, "wb") as f:
        f.write(file_bytes)

    # Tenant-scoped Supabase Storage (falls back cleanly to local path when unconfigured)
    proj = db.get(Project, project_id)
    org_id = str(proj.organization_id) if proj else "global"
    tenant_path = get_tenant_storage_path(org_id, str(project_id), str(doc_id), filename)
    persisted_path = storage.upload_file(
        bucket=BUCKET_DOCUMENTS,
        path=tenant_path,
        content=file_bytes,
        content_type=content_type,
    )
    return _persist_parsed_document(
        db=db,
        project_id=project_id,
        doc_id=doc_id,
        filename=filename,
        content_type=content_type,
        file_bytes=file_bytes,
        storage_path=persisted_path if persisted_path.startswith("supabase://") else local_path,
    )


def finalize_signed_uploaded_document(
    db: Session,
    project_id: uuid.UUID,
    doc_id: uuid.UUID,
    filename: str,
    content_type: str,
    storage_path: str,
) -> Document:
    """Download directly-uploaded document from Supabase Storage, verify, and persist."""
    proj = db.get(Project, project_id)
    org_id = str(proj.organization_id) if proj else "global"
    expected_prefix = f"supabase://{BUCKET_DOCUMENTS}/{org_id}/{project_id}/{doc_id}/"
    if not storage_path.startswith(expected_prefix):
        raise HTTPException(status_code=403, detail="Invalid storage path scope for this project")
    try:
        file_bytes, _ = storage.download_file(storage_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Uploaded document object not found in storage")
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    return _persist_parsed_document(
        db=db,
        project_id=project_id,
        doc_id=doc_id,
        filename=filename,
        content_type=content_type,
        file_bytes=file_bytes,
        storage_path=storage_path,
    )

def run_extraction_for_document(
    db: Session,
    document: Document,
    mode: str = "heuristic",
    provider: Optional[str] = None,
    model: Optional[str] = None,
    replace_drafts: bool = False,
    authorized: bool = False
) -> tuple[List[AcceptanceCriterion], Dict[str, Any]]:
    document = require_editable_document(db, document.id)
    if not document.extracted_text:
        raise HTTPException(status_code=400, detail="Document contains no extracted text to process")

    project = db.get(Project, document.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Associated project not found")

    org_id = project.organization_id
    is_authorized = authorized or getattr(project, "ai_processing_authorized", False)
    prompt_version = "v2.4-verbatim-source"
    active_provider = provider or ("cloudflare" if mode == "live" else "heuristic")
    active_model = model or (
        settings.CLOUDFLARE_AI_MODEL if active_provider == "cloudflare" else settings.LLAMACPP_MODEL
    )

    metadata: Dict[str, Any] = {
        "mode": mode,
        "provider": active_provider,
        "model": active_model if mode == "live" else "nlp-rule-extractor-v1",
        "cached": False,
        "chunks_processed": 1,
        "neurons_consumed": 0,
    }

    # 1. Caching Check (Tenancy, Document SHA-256, Model, Prompt Version)
    if mode == "live":
        if not is_authorized:
            raise HTTPException(status_code=403, detail="External AI processing is not authorized for this project.")
        cached_entry = db.exec(
            select(AIExtractionCache)
            .where(
                AIExtractionCache.organization_id == org_id,
                AIExtractionCache.document_sha256 == document.sha256,
                AIExtractionCache.provider == active_provider,
                AIExtractionCache.model == active_model,
                AIExtractionCache.prompt_version == prompt_version
            )
        ).first()

        if cached_entry:
            cached_criteria = [CriterionExtractionItem(**item) for item in cached_entry.criteria_json]
            metadata.update({
                "cached": True,
                "provider": cached_entry.provider,
                "model": cached_entry.model,
                "latency_ms": 0.0,
                "neurons_consumed": 0,
            })
            result = RequirementExtractionResult(
                provider=cached_entry.provider,
                model=cached_entry.model,
                mode="live",
                criteria=cached_criteria,
                cached=True
            )
        else:
            # 2. Check and Reserve Quota (Global 10k Neurons/day, Org budget)
            estimated_neurons = 150
            try:
                check_and_reserve_quota(db, org_id, provider=active_provider, estimated_neurons=estimated_neurons)
            except LocalBudgetExceeded as qe:
                raise HTTPException(status_code=429, detail=str(qe))

            try:
                result = extract_requirements(
                    document.extracted_text,
                    mode="live",
                    provider=active_provider,
                    model=active_model,
                    authorized=is_authorized
                )
                budget_charge = (math.ceil(result.neurons_consumed) if result.neurons_consumed is not None
                                 else result.estimated_neurons if result.estimated_neurons is not None else estimated_neurons)
                commit_quota(
                    db=db,
                    org_id=org_id,
                    provider=active_provider,
                    actual_neurons=budget_charge,
                    estimated_neurons=estimated_neurons
                )
                # A savepoint handles a competing insert without rolling back unrelated work.
                from sqlalchemy.exc import IntegrityError
                try:
                    cache_record = AIExtractionCache(
                        organization_id=org_id,
                        project_id=project.id,
                        document_sha256=document.sha256,
                        provider=result.provider,
                        model=result.model,
                        prompt_version=prompt_version,
                        criteria_json=[c.model_dump() for c in result.criteria],
                        chunks_processed=result.chunks_processed,
                        total_neurons=budget_charge,
                        total_tokens=0
                    )
                    with db.begin_nested():
                        db.add(cache_record)
                        db.flush()
                except IntegrityError:
                    existing = db.exec(
                        select(AIExtractionCache).where(
                            AIExtractionCache.organization_id == org_id,
                            AIExtractionCache.document_sha256 == document.sha256,
                            AIExtractionCache.model == result.model,
                            AIExtractionCache.prompt_version == prompt_version,
                        )
                    ).first()
                    if not existing:
                        raise

                metadata.update({
                    "chunks_processed": result.chunks_processed,
                    "latency_ms": result.latency_ms,
                    "neurons_consumed": result.neurons_consumed,
                    "estimated_neurons": result.estimated_neurons
                })
            except AIAuthorizationError as ae:
                release_quota(db, org_id, provider=active_provider, estimated_neurons=estimated_neurons)
                raise HTTPException(status_code=403, detail=str(ae))
            except AIQuotaExhaustedError as qe:
                release_quota(db, org_id, provider=active_provider, estimated_neurons=estimated_neurons)
                raise HTTPException(status_code=429, detail=str(qe))
            except AIProviderError as exc:
                release_quota(db, org_id, provider=active_provider, estimated_neurons=estimated_neurons)
                raise HTTPException(status_code=exc.status_code, detail=str(exc))
            except Exception as exc:
                release_quota(db, org_id, provider=active_provider, estimated_neurons=estimated_neurons)
                raise HTTPException(status_code=503, detail=str(exc))
    else:
        # Heuristic deterministic NLP mode
        result = extract_requirements(document.extracted_text, mode=mode, authorized=True)
        metadata.update({
            "provider": result.provider,
            "model": result.model,
            "mode": result.mode,
            "chunks_processed": result.chunks_processed
        })

    # Provider quota helpers may commit, releasing the initial lock. Recheck before writing.
    document = require_editable_document(db, document.id)
    # Persist criteria to database
    existing = db.exec(select(AcceptanceCriterion).where(AcceptanceCriterion.document_id == document.id)).all()

    if replace_drafts or (existing and all(c.status == "draft" for c in existing)):
        for c in [item for item in existing if item.status == "draft"]:
            db.delete(c)
        db.flush()
        existing = [item for item in existing if item.status != "draft"]

    existing_keys = {c.key for c in existing}
    criteria_objs = []

    for item in result.criteria:
        if item.key in existing_keys:
            continue
        # Deterministic Backend Guardrail: AI outputs are strictly draft!
        # AI never approves requirements, marks human tests passed, or authorizes sign-off.
        crit = AcceptanceCriterion(
            document_id=document.id,
            project_id=document.project_id,
            key=item.key,
            title=item.title,
            criterion_text=item.criterion_text,
            source_location=item.source_location,
            source_excerpt=item.source_excerpt,
            is_mandatory=item.is_mandatory,
            ambiguity=item.ambiguity,
            missing_details=item.missing_details,
            status="draft",
            version_number=1,
            reviewed_by=None,
            reviewed_at=None
        )
        db.add(crit)
        criteria_objs.append(crit)

    db.commit()
    persisted = db.exec(select(AcceptanceCriterion).where(AcceptanceCriterion.document_id == document.id).order_by(AcceptanceCriterion.key)).all()
    metadata["criteria_count"] = len(persisted)
    metadata["quota_status"] = get_quota_status(db, org_id)

    return persisted, metadata

def is_document_locked(db: Session, document_id: uuid.UUID) -> bool:
    doc = db.get(Document, document_id)
    if doc and doc.status == "approved":
        return True
    approved_ver = db.exec(
        select(DocumentVersion).where(
            DocumentVersion.document_id == document_id,
            DocumentVersion.is_approved == True
        )
    ).first()
    return approved_ver is not None

def _norm_req_text(value: Optional[str]) -> str:
    return " ".join((value or "").split()).strip().lower()


def _enforce_mandatory_ambiguity_resolution(
    db: Session,
    criterion: AcceptanceCriterion,
    document: Document,
    user_id: uuid.UUID,
    update_data: Dict[str, Any],
    target_ambiguity: str,
    target_status: str,
) -> str:
    """Enforce RELEASE-001: mandatory ambiguities cannot be cleared/approved via dropdown alone."""
    is_mand = bool(update_data.get("is_mandatory", criterion.is_mandatory))
    resolving = criterion.ambiguity in ("ambiguous", "contradictory") and is_mand and (
        target_ambiguity == "clear" or target_status == "approved"
    )
    if not resolving:
        return (update_data.get("resolution_disposition") or "").strip()

    from app.modules.requirements.ai import evaluate_ambiguity_and_contradiction

    target_title = str(update_data.get("title", criterion.title))
    target_text = str(update_data.get("criterion_text", criterion.criterion_text))
    text_changed = _norm_req_text(target_text) != _norm_req_text(criterion.criterion_text)
    rationale = str(update_data.get("review_note") or "").strip()
    disposition = str(update_data.get("resolution_disposition") or "clarified").strip()
    if disposition not in {"clarified", "authorized_exception"}:
        reject_decision(
            db, "criterion_review_rejected", user_id, document, 422,
            "Choose a valid ambiguity resolution disposition ('clarified' or 'authorized_exception').",
            criterion.id,
        )

    had_missing_details = bool((criterion.missing_details or "").strip())
    eval_amb, eval_msg = evaluate_ambiguity_and_contradiction(target_title, target_text, "")
    still_vague = eval_amb in ("ambiguous", "contradictory")

    if disposition == "authorized_exception":
        if len(rationale) < 20:
            reject_decision(
                db, "criterion_review_rejected", user_id, document, 422,
                "Authorized Exception disposition for an unresolved mandatory ambiguity requires a substantive rationale (>= 20 characters) in Review Decision.",
                criterion.id,
            )
        return disposition

    # Default 'clarified' resolution path
    if had_missing_details or still_vague:
        if not text_changed or len(target_text.strip()) < 15:
            reject_decision(
                db, "criterion_review_rejected", user_id, document, 422,
                "Mandatory ambiguous criteria cannot be marked clear or approved without substantively clarifying Criterion Statement (or explicitly choosing Authorized Exception with rationale).",
                criterion.id,
            )
        if still_vague:
            reject_decision(
                db, "criterion_review_rejected", user_id, document, 422,
                f"Revised Criterion Statement remains {eval_amb}: {eval_msg or 'remove subjective/contradictory terms or record an Authorized Exception with rationale.'}",
                criterion.id,
            )
        new_missing = update_data.get("missing_details", criterion.missing_details)
        if had_missing_details and _norm_req_text(new_missing) == _norm_req_text(criterion.missing_details):
            reject_decision(
                db, "criterion_review_rejected", user_id, document, 422,
                "Resolve or clear Missing Details alongside revising Criterion Statement before marking this mandatory requirement clear.",
                criterion.id,
            )
    elif not text_changed and len(rationale) < 15:
        reject_decision(
            db, "criterion_review_rejected", user_id, document, 422,
            "Cannot clear or approve an ambiguous mandatory requirement without updating Criterion Statement or providing clarification rationale (>= 15 characters).",
            criterion.id,
        )
    return disposition


def update_criterion_review(
    db: Session,
    criterion_id: uuid.UUID,
    user_id: uuid.UUID,
    update_data: Dict[str, Any]
) -> AcceptanceCriterion:
    criterion = db.get(AcceptanceCriterion, criterion_id)
    if not criterion:
        raise HTTPException(status_code=404, detail="Acceptance criterion not found")

    document = require_editable_document(db, criterion.document_id, user_id)
    db.refresh(criterion)
    before = criterion.model_dump(mode='json')

    # Ambiguity and Approval Validation (FUNC-004 & RELEASE-001)
    target_ambiguity = update_data.get("ambiguity", criterion.ambiguity)
    target_status = update_data.get("status", criterion.status)

    if (target_status not in {'draft', 'reviewed', 'approved', 'rejected'}
            or target_ambiguity not in {'clear', 'ambiguous', 'contradictory'}
            or any(key in update_data and (not isinstance(update_data[key], str) or not update_data[key].strip())
                   for key in ('title', 'criterion_text'))):
        reject_decision(db, 'criterion_review_rejected', user_id, document, 422,
                        'Choose a valid review status and ambiguity; title and requirement text cannot be empty.', criterion.id)

    if 'status' not in update_data and criterion.status == 'approved' and any(
            key in update_data and update_data[key] != getattr(criterion, key)
            for key in ('title', 'criterion_text', 'is_mandatory', 'ambiguity', 'missing_details')):
        target_status = 'reviewed'
        update_data = {**update_data, 'status': target_status}

    if target_status == "approved" and target_ambiguity in ("ambiguous", "contradictory"):
        reject_decision(db, 'criterion_review_rejected', user_id, document, 422,
                        f"Cannot approve criterion with unresolved {target_ambiguity} status. Resolve ambiguity before approving.", criterion.id)

    disposition_used = _enforce_mandatory_ambiguity_resolution(
        db, criterion, document, user_id, update_data, target_ambiguity, target_status
    )

    if target_ambiguity in ("ambiguous", "contradictory") and criterion.status == "approved" and "status" not in update_data:
        criterion.status = "draft"

    # Preserve original source_excerpt & source_location (never in allowed_fields).
    allowed_fields = {"title", "criterion_text", "is_mandatory", "ambiguity", "missing_details", "status"}
    for k, v in update_data.items():
        if k in allowed_fields and v is not None:
            setattr(criterion, k, v)

    criterion.reviewed_by = user_id
    criterion.reviewed_at = utc_now()
    criterion.version_number += 1
    criterion.updated_at = utc_now()

    db.add(criterion)
    record_decision(db, 'criterion_reviewed', user_id, document, criterion.id,
                    result='accepted', before=before, after=criterion.model_dump(mode='json'),
                    review_note=update_data.get('review_note', ''),
                    resolution_disposition=disposition_used or None)
    db.commit()
    db.refresh(criterion)
    return criterion

def approve_document_version(
    db: Session,
    document: Document,
    user_id: uuid.UUID
) -> DocumentVersion:
    document = require_editable_document(db, document.id, user_id)
    criteria = db.exec(select(AcceptanceCriterion).where(AcceptanceCriterion.document_id == document.id)).all()
    if not criteria:
        reject_decision(db, 'baseline_approval_rejected', user_id, document, 400,
                        'Cannot approve document version without extracted criteria')

    # Check mandatory criteria review status
    unreviewed_mandatory = [c for c in criteria if c.is_mandatory and c.status != 'approved']
    if unreviewed_mandatory:
        keys = ", ".join(c.key for c in unreviewed_mandatory)
        reject_decision(db, 'baseline_approval_rejected', user_id, document, 400,
                        f'Cannot approve document version: mandatory criteria unreviewed ({keys})')

    # Check unresolved ambiguities on mandatory criteria (FUNC-004)
    ambiguous_mandatory = [c for c in criteria if c.is_mandatory and c.ambiguity in ("ambiguous", "contradictory")]
    if ambiguous_mandatory:
        keys = ", ".join(c.key for c in ambiguous_mandatory)
        reject_decision(db, 'baseline_approval_rejected', user_id, document, 400,
                        f'Cannot approve document baseline: mandatory criteria have unresolved ambiguities or contradictions ({keys}). All mandatory criteria must be clear before baseline approval.')

    snapshot = [c.model_dump(mode="json") for c in sorted(criteria, key=lambda c: (c.key, str(c.id)))]
    content_digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    version_count = len(db.exec(select(DocumentVersion).where(DocumentVersion.document_id == document.id)).all())

    doc_version = DocumentVersion(
        document_id=document.id,
        version_number=version_count + 1,
        sha256=document.sha256,
        content_digest=content_digest,
        is_approved=True,
        approved_by=user_id,
        approved_at=utc_now(),
        criteria_snapshot=snapshot
    )
    document.status = "approved"
    db.add(document)
    db.add(doc_version)
    record_decision(db, 'document_version_approved', user_id, document, doc_version.id,
                    result='accepted', content_digest=content_digest, version_number=doc_version.version_number)
    db.commit()
    db.refresh(doc_version)

    from app.modules.releases.service import bind_approved_document_to_awaiting_releases
    bind_approved_document_to_awaiting_releases(db, document.project_id, doc_version, actor_id=user_id)
    db.refresh(doc_version)
    return doc_version


def create_document_revision(db, document_id, user_id):
    document = lock_document(db, document_id)
    if not is_document_locked(db, document_id):
        reject_decision(db, 'baseline_revision_rejected', user_id, document, 409,
                        'Only an approved baseline can be revised. Edit the current draft directly.')
    values = document.model_dump(exclude={'id', 'created_at', 'updated_at', 'parent_document_id', 'status'})
    revision = Document(**values, parent_document_id=document.id, status='parsed')
    db.add(revision)
    db.flush()
    for criterion in db.exec(select(AcceptanceCriterion).where(AcceptanceCriterion.document_id == document.id)).all():
        values = criterion.model_dump(exclude={'id', 'document_id', 'status', 'reviewed_by', 'reviewed_at', 'version_number', 'created_at', 'updated_at'})
        db.add(AcceptanceCriterion(**values, document_id=revision.id, status='draft'))
    record_decision(db, 'document_revision_created', user_id, document, revision.id,
                    result='accepted', parent_document_id=str(document.id))
    db.commit()
    db.refresh(revision)
    return revision

def calculate_requirement_coverage(db: Session, document_id: uuid.UUID) -> Dict[str, Any]:
    criteria = db.exec(select(AcceptanceCriterion).where(AcceptanceCriterion.document_id == document_id)).all()
    total = len(criteria)
    mandatory = [c for c in criteria if c.is_mandatory]
    # FUNC-004: Only criteria that are BOTH approved AND clear count towards readiness
    ready_mandatory = [c for c in mandatory if c.status == "approved" and c.ambiguity == "clear"]
    approved = [c for c in criteria if c.status == "approved"]
    clear = [c for c in criteria if c.ambiguity == "clear"]
    ambiguous = [c for c in criteria if c.ambiguity == "ambiguous"]
    contradictory = [c for c in criteria if c.ambiguity == "contradictory"]

    mandatory_pct = (len(ready_mandatory) / len(mandatory) * 100) if mandatory else 0.0
    is_ready = total > 0 and len(ready_mandatory) == len(mandatory) and len(ambiguous) == 0 and len(contradictory) == 0

    return {
        "total_criteria": total,
        "mandatory_count": len(mandatory),
        "approved_count": len(approved),
        "clear_count": len(clear),
        "ambiguous_count": len(ambiguous),
        "contradictory_count": len(contradictory),
        "ready_mandatory_count": len(ready_mandatory),
        "mandatory_approved_percentage": mandatory_pct,
        "is_ready_for_cycle": is_ready,
        "unresolved_ambiguous_mandatory": [c.key for c in mandatory if c.ambiguity in ("ambiguous", "contradictory")]
    }
