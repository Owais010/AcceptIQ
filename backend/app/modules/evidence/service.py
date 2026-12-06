import os
import json
import secrets
import hashlib
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from fastapi import HTTPException
from sqlmodel import Session, select
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact, utc_now
from app.modules.releases.models import Assignment, ReleaseCycle, ChecklistItem
from app.modules.organizations.models import Project
from app.modules.evidence.engine import evaluate_session_evidence
from app.core.config import settings
from app.core.storage import BUCKET_EVIDENCE, get_tenant_storage_path, storage

_MAX_RRWEB_STREAM_BYTES = 25 * 1024 * 1024
_ALLOWED_ARTIFACT_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".pdf", ".txt", ".json", ".log", ".csv"}
_IMAGE_SIGNATURES = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".webp": (b"RIFF",),
}


def get_evidence_storage_dir() -> Path:
    return settings.get_evidence_storage_dir()

EVIDENCE_STORAGE_DIR = settings.get_evidence_storage_dir()

def ensure_evidence_storage():
    get_evidence_storage_dir().mkdir(parents=True, exist_ok=True)

def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()

def exchange_launch_token(
    db: Session,
    session_id: uuid.UUID,
    launch_token: str
) -> Tuple[str, datetime]:
    session = db.exec(
        select(ExecutionSession)
        .where(ExecutionSession.id == session_id)
        .with_for_update()
    ).first()
    if not session:
        raise HTTPException(status_code=404, detail="Execution session not found")
    from app.modules.releases.eligibility import require_execution_eligibility
    require_execution_eligibility(db, db.get(Assignment, session.assignment_id), session.tester_id, db.get(ReleaseCycle, session.release_id))

    if session.status != "active":
        raise HTTPException(status_code=409, detail=f"Execution session is {session.status}, not active")

    session_exp = session.expires_at if session.expires_at.tzinfo is not None else session.expires_at.replace(tzinfo=timezone.utc)
    if session_exp < utc_now():
        raise HTTPException(status_code=400, detail="Execution session has expired")

    if session.launch_token_consumed_at is not None:
        raise HTTPException(status_code=409, detail="One-time launch token has already been consumed")

    provided_hash = hash_token(launch_token)
    if not secrets.compare_digest(provided_hash, session.token_hash):
        raise HTTPException(status_code=401, detail="Invalid launch token")

    now = utc_now()
    session.launch_token_consumed_at = now
    browser_token = secrets.token_urlsafe(32)
    session.browser_token_hash = hash_token(browser_token)

    db.add(session)
    db.commit()
    db.refresh(session)

    return browser_token, session.expires_at

def start_execution_session(
    db: Session,
    assignment_id: uuid.UUID,
    tester_id: uuid.UUID,
    duration_minutes: int = 60
) -> Tuple[ExecutionSession, str]:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")

    cycle = db.get(ReleaseCycle, assignment.release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    from app.modules.releases.eligibility import require_execution_eligibility
    require_execution_eligibility(db, assignment, tester_id, cycle)

    # Generate one-time exchange token
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_token(raw_token)

    now = utc_now()
    session = ExecutionSession(
        assignment_id=assignment.id,
        tester_id=tester_id,
        release_id=cycle.id,
        build_id=cycle.build_id,
        token_hash=token_hash,
        consent_given=False,
        status="active",
        achieved_assurance_level="none",
        verification_status="no_evidence",
        started_at=now,
        expires_at=now + timedelta(minutes=duration_minutes)
    )
    db.add(session)

    # Mark assignment in progress
    if assignment.status == "not_started":
        assignment.status = "in_progress"
        assignment.updated_at = now
        db.add(assignment)

    db.commit()
    db.refresh(session)
    return session, raw_token

def set_session_consent(db: Session, session_id: uuid.UUID, consent: bool = True) -> ExecutionSession:
    session = db.get(ExecutionSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Execution session not found")
    session.consent_given = consent
    db.add(session)
    db.commit()
    db.refresh(session)
    return session

def ingest_browser_events(
    db: Session,
    session_id: uuid.UUID,
    events: List[Dict[str, Any]]
) -> int:
    session = db.get(ExecutionSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Execution session not found")

    count = 0
    now = utc_now()
    for evt in events:
        event_id = evt.get("event_id") or f"brw-{uuid.uuid4().hex[:12]}"
        existing = db.exec(select(EvidenceEvent).where(EvidenceEvent.event_id == event_id)).first()
        if existing:
            continue
        payload = evt.get("payload", {})
        payload_hash = hashlib.sha256(str(payload).encode()).hexdigest()
        e_obj = EvidenceEvent(
            session_id=session.id,
            event_id=event_id,
            source="browser",
            event_type=evt.get("event_type", "dom_event"),
            trust_tier="browser_untrusted",
            occurred_at=now,
            payload=payload,
            hash=payload_hash
        )
        db.add(e_obj)
        count += 1

    db.commit()
    return count

def ingest_rrweb_events(
    db: Session,
    session_id: uuid.UUID,
    events: List[Dict[str, Any]]
) -> int:
    session = db.get(ExecutionSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Execution session not found")
    ensure_evidence_storage()
    file_path = get_evidence_storage_dir() / f"rrweb_{session_id}.json"
    remote_key = f"rrweb/{session_id}.json"
    existing_events = []
    if settings.IS_SERVERLESS and storage.is_supabase_enabled:
        try:
            raw_bytes, _ = storage.download_file(f"supabase://{BUCKET_EVIDENCE}/{remote_key}")
            existing_events = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            if file_path.exists():
                try:
                    with open(file_path, "r", encoding="utf-8") as f:
                        existing_events = json.load(f)
                except Exception:
                    existing_events = []
    elif file_path.exists():
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                existing_events = json.load(f)
        except Exception:
            existing_events = []
    elif storage.is_supabase_enabled:
        try:
            raw_bytes, _ = storage.download_file(f"supabase://{BUCKET_EVIDENCE}/{remote_key}")
            existing_events = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            existing_events = []
    existing_events.extend(events)
    encoded_events = json.dumps(existing_events).encode("utf-8")
    if len(encoded_events) > _MAX_RRWEB_STREAM_BYTES:
        raise HTTPException(status_code=413, detail="Recorded session replay exceeds 25 MiB storage limit.")
    file_path.write_bytes(encoded_events)
    if storage.is_supabase_enabled:
        storage.upload_file(BUCKET_EVIDENCE, remote_key, encoded_events, "application/json")

    event_id = f"rrweb-{session_id}-{len(existing_events)}"
    existing_ev = db.exec(select(EvidenceEvent).where(EvidenceEvent.event_id == event_id)).first()
    if not existing_ev:
        db.add(EvidenceEvent(
            session_id=session.id,
            event_id=event_id,
            source="browser_rrweb",
            event_type="rrweb.batch_recorded",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"event_count": len(events), "total_events": len(existing_events)},
            hash=hashlib.sha256(str(len(existing_events)).encode()).hexdigest()
        ))
        db.commit()
    return len(events)

def get_rrweb_events(session_id: uuid.UUID) -> List[Dict[str, Any]]:
    ensure_evidence_storage()
    file_path = get_evidence_storage_dir() / f"rrweb_{session_id}.json"
    if settings.IS_SERVERLESS and storage.is_supabase_enabled:
        try:
            raw_bytes, _ = storage.download_file(f"supabase://{BUCKET_EVIDENCE}/rrweb/{session_id}.json")
            return json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            pass
    if file_path.exists():
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    if storage.is_supabase_enabled:
        try:
            raw_bytes, _ = storage.download_file(f"supabase://{BUCKET_EVIDENCE}/rrweb/{session_id}.json")
            return json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            return []
    return []

def ingest_authenticated_backend_event(
    db: Session,
    session_id: uuid.UUID,
    event_id: str,
    event_type: str,
    build_id: str,
    operation_id: str,
    attributes: Dict[str, Any]
) -> EvidenceEvent:
    session = db.get(ExecutionSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Execution session not found")

    if session.status != "active":
        raise HTTPException(status_code=409, detail=f"Execution session is {session.status}, not active")

    session_exp = session.expires_at if session.expires_at.tzinfo is not None else session.expires_at.replace(tzinfo=timezone.utc)
    if session_exp < utc_now():
        raise HTTPException(status_code=400, detail="Execution session has expired")

    if not session.consent_given:
        raise HTTPException(status_code=403, detail="Tester consent has not been granted for this execution session")

    if session.build_id != build_id:
        raise HTTPException(
            status_code=400,
            detail=f"Event build_id '{build_id}' does not match active session build_id '{session.build_id}'"
        )

    payload = {
        "build_id": build_id,
        "operation_id": operation_id,
        "attributes": attributes
    }
    payload_hash = hashlib.sha256(json.dumps({**payload, 'event_type': event_type}, sort_keys=True).encode("utf-8")).hexdigest()

    existing = db.exec(select(EvidenceEvent).where(EvidenceEvent.event_id == event_id)).first()
    if existing:
        if existing.hash == payload_hash and existing.session_id == session.id:
            return existing
        raise HTTPException(
            status_code=409,
            detail="Duplicate event_id detected with conflicting payload or session binding (replay/tamper rejected)"
        )

    event = EvidenceEvent(
        session_id=session.id,
        event_id=event_id,
        source="backend_service",
        event_type=event_type,
        trust_tier="authenticated_backend",
        occurred_at=utc_now(),
        payload=payload,
        hash=payload_hash
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event

def read_verified_artifact(artifact: EvidenceArtifact) -> bytes:
    if artifact.storage_path.startswith("supabase://"):
        try:
            contents, _ = storage.download_file(artifact.storage_path)
        except FileNotFoundError:
            raise HTTPException(404, "Artifact file unavailable")
    else:
        path = Path(artifact.storage_path).resolve()
        if path.parent != get_evidence_storage_dir().resolve() or not path.is_file():
            raise HTTPException(404, "Artifact file unavailable")
        contents = path.read_bytes()
    if len(contents) != artifact.file_size or hashlib.sha256(contents).hexdigest() != artifact.sha256:
        raise HTTPException(409, "Artifact integrity verification failed")
    return contents

def _sanitize_artifact_filename(filename: str) -> str:
    base = Path(filename or "artifact.png").name
    cleaned = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in base).strip("._")
    return cleaned or "artifact.bin"


def _validate_and_persist_artifact(
    db: Session,
    session: ExecutionSession,
    filename: str,
    content_type: str,
    file_bytes: bytes,
    storage_path_override: Optional[str] = None,
) -> EvidenceArtifact:
    ext = Path(filename or "").suffix.lower()
    normalized_ct = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if ext not in _ALLOWED_ARTIFACT_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported evidence file type '{ext}'. Allowed: {', '.join(sorted(_ALLOWED_ARTIFACT_EXTENSIONS))}.",
        )
    if normalized_ct in {"image/svg+xml", "text/html", "application/xhtml+xml", "application/javascript", "text/javascript"}:
        raise HTTPException(status_code=400, detail=f"Executable/active evidence MIME type '{normalized_ct}' is prohibited.")
    if ext == ".pdf" and not file_bytes.lstrip().startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF artifact signature.")

    if normalized_ct.startswith("image/") or ext in {".png", ".jpg", ".jpeg", ".webp"}:
        sigs = _IMAGE_SIGNATURES.get(ext, ())
        if sigs and not any(file_bytes.startswith(sig) for sig in sigs):
            raise HTTPException(status_code=400, detail="Invalid or corrupt screenshot artifact: signature does not match file extension.")
        if ext == ".webp" and file_bytes[8:12] != b"WEBP":
            raise HTTPException(status_code=400, detail="Invalid or corrupt screenshot artifact: invalid WebP image signature.")
        try:
            import io
            from PIL import Image
            Image.MAX_IMAGE_PIXELS = 25_000_000
            img = Image.open(io.BytesIO(file_bytes))
            img.verify()
            img = Image.open(io.BytesIO(file_bytes))
            if img.width < 100 or img.height < 100:
                raise ValueError("Screenshot resolution below minimum requirements (100x100).")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid or corrupt screenshot artifact: {e}")

    sha256 = hashlib.sha256(file_bytes).hexdigest()
    final_storage_path = storage_path_override
    if not final_storage_path:
        ensure_evidence_storage()
        safe_name = _sanitize_artifact_filename(filename)
        storage_filename = f"{session.id}_{uuid.uuid4().hex[:8]}_{safe_name}"
        local_path = str(get_evidence_storage_dir() / storage_filename)
        with open(local_path, "wb") as f:
            f.write(file_bytes)

        cycle = db.get(ReleaseCycle, session.release_id)
        project_id = str(cycle.project_id) if cycle else "global"
        proj = db.get(Project, cycle.project_id) if cycle else None
        org_id = str(proj.organization_id) if proj else "global"
        tenant_path = get_tenant_storage_path(org_id, project_id, f"session_{session.id}", storage_filename)
        persisted_path = storage.upload_file(
            bucket=BUCKET_EVIDENCE,
            path=tenant_path,
            content=file_bytes,
            content_type=content_type,
        )
        final_storage_path = persisted_path if persisted_path.startswith("supabase://") else local_path

    artifact = EvidenceArtifact(
        session_id=session.id,
        filename=filename,
        content_type=content_type,
        file_size=len(file_bytes),
        sha256=sha256,
        storage_path=final_storage_path
    )
    db.add(artifact)
    db.commit()
    db.refresh(artifact)
    return artifact


def save_artifact(
    db: Session,
    session_id: uuid.UUID,
    filename: str,
    content_type: str,
    file_bytes: bytes
) -> EvidenceArtifact:
    session = db.get(ExecutionSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Execution session not found")
    return _validate_and_persist_artifact(db, session, filename, content_type, file_bytes)


def finalize_signed_artifact(
    db: Session,
    session_id: uuid.UUID,
    filename: str,
    content_type: str,
    storage_path: str,
) -> EvidenceArtifact:
    """Validate and register an evidence artifact uploaded directly to Supabase Storage."""
    session = db.get(ExecutionSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Execution session not found")
    cycle = db.get(ReleaseCycle, session.release_id)
    project_id = str(cycle.project_id) if cycle else "global"
    proj = db.get(Project, cycle.project_id) if cycle else None
    org_id = str(proj.organization_id) if proj else "global"
    expected_prefix = f"supabase://{BUCKET_EVIDENCE}/{org_id}/{project_id}/session_{session.id}/"
    if not storage_path.startswith(expected_prefix):
        raise HTTPException(status_code=403, detail="Invalid evidence storage path scope for this session")
    try:
        file_bytes, _ = storage.download_file(storage_path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Uploaded artifact object not found in storage")
    if len(file_bytes) == 0:
        raise HTTPException(status_code=400, detail="Cannot upload empty artifact")
    if len(file_bytes) > 16 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Evidence files must be 16 MiB or smaller.")
    return _validate_and_persist_artifact(db, session, filename, content_type, file_bytes, storage_path_override=storage_path)

def submit_session_and_evaluate(
    db: Session,
    session_id: uuid.UUID,
    tester_attestation: str = "passed",
    tester_notes: Optional[str] = None
) -> Tuple[ExecutionSession, str]:
    session = db.get(ExecutionSession, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Execution session not found")

    if tester_attestation not in {'passed', 'failed', 'blocked', 'pending'}:
        raise HTTPException(422, 'Choose passed, failed, blocked, or pending attestation.')

    # Lock release cycle to prevent evidence submission against approved/superseded cycles
    cycle = db.exec(
        select(ReleaseCycle)
        .where(ReleaseCycle.id == session.release_id)
        .with_for_update()
    ).first()
    if cycle and cycle.status in ("approved", "superseded", "rejected"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot submit evidence on a {cycle.status} release cycle."
        )

    assignment = db.get(Assignment, session.assignment_id)
    from app.modules.releases.eligibility import require_execution_eligibility
    require_execution_eligibility(db, assignment, session.tester_id, cycle)
    item = db.get(ChecklistItem, assignment.item_id) if assignment else None

    events = db.exec(select(EvidenceEvent).where(EvidenceEvent.session_id == session.id)).all()
    artifacts = db.exec(select(EvidenceArtifact).where(EvidenceArtifact.session_id == session.id)).all()

    min_required_level = item.min_assurance_level if item else "L3"
    verification_rule = item.verification_rule if item else None

    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level=min_required_level,
        verification_rule=verification_rule,
        events=events,
        artifacts=artifacts,
        tester_attestation=tester_attestation
    )

    session.status = "submitted"
    session.completed_at = utc_now()
    session.achieved_assurance_level = achieved
    session.verification_status = status
    session.verification_reason = reason

    if assignment:
        # Separate tester attestation, evidence assurance, and observed business outcome
        if tester_attestation == "failed":
            assignment.status = "failed"
            assignment.notes = f"Tester reported test failed: {tester_notes or 'Defect observed'}. Evidence assurance: {status} ({achieved})."
        elif tester_attestation == "blocked":
            assignment.status = "blocked"
            assignment.notes = f"Tester reported execution blocked: {tester_notes or 'Blocker encountered'}. Evidence assurance: {status} ({achieved})."
        elif tester_attestation == "pending":
            assignment.status = "in_progress"
            assignment.notes = f"Evidence submitted; explicit tester decision pending. {reason}"
        else:
            # Tester attested passed
            if status == "verified":
                assignment.status = "passed"
                assignment.notes = f"Tester passed & evidence verified: {reason}"
            elif status == "inconsistent":
                assignment.status = "failed"
                assignment.notes = f"Contradictory outcome observed despite tester pass: {reason}"
            else:
                assignment.status = "in_progress"
                assignment.notes = f"Evidence insufficient ({achieved} vs required {min_required_level}): {reason}"
        assignment.updated_at = utc_now()
        db.add(assignment)

    db.add(session)
    from app.modules.requirements.service import record_decision
    record_decision(db, 'evidence_submitted', session.tester_id, cycle, session.id,
                    result=status, level=achieved, build_id=cycle.build_id, tester_decision=tester_attestation)
    record_decision(db, 'evidence_verified', session.tester_id, cycle, session.id,
                    result=status, level=achieved, reason=reason)
    db.commit()
    db.refresh(session)
    return session, reason
