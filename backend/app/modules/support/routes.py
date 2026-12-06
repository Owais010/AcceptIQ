import json
import logging
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.core.config import settings
from app.modules.organizations.service import Actor, DB, current_user, rate_limit

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/support", tags=["support"])

_TICKET_RE = re.compile(r"^AIQ-\d{6}-\d{6}$")


def _get_support_log_path() -> Path:
    data_dir = (
        settings.storage_path / "support"
        if settings.IS_SERVERLESS
        else Path(__file__).resolve().parents[2] / "data"
    )
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        data_dir = settings.storage_path / "support"
        data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "support_inquiries.jsonl"


INQUIRIES_LOG = _get_support_log_path()


class InquiryCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    email: str = Field(..., min_length=5, max_length=120)
    topic: str = Field(..., max_length=50)
    message: str = Field(..., min_length=10, max_length=2000)

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, v: str) -> str:
        v = v.strip()
        if "@" not in v or "." not in v.split("@")[-1] or len(v.split("@")[0]) < 1:
            raise ValueError("Enter a valid email address.")
        return v


class InquiryResponse(BaseModel):
    ticket_number: str
    status: str
    name: str
    topic: str
    created_at: str


class InquiryDetailResponse(BaseModel):
    ticket_number: str
    status: str
    name: str
    topic: str
    message: str
    created_at: str


def _optional_submitter_id(request: Request, db: DB) -> Optional[str]:
    has_auth = bool(request.cookies.get("acceptiq_session") or request.headers.get("Authorization", "").startswith("Bearer "))
    if not has_auth:
        return None
    try:
        user = current_user(request, db)
        return str(user.id)
    except HTTPException:
        return None


@router.post("/inquiries", response_model=InquiryResponse)
def submit_support_inquiry(inquiry: InquiryCreate, request: Request, db: DB):
    rate_limit(request, "support_inquiry", limit=5, seconds=300)
    ticket_number = f"AIQ-{datetime.now(timezone.utc).strftime('%Y%m')}-{secrets.randbelow(900000) + 100000}"
    now_iso = datetime.now(timezone.utc).isoformat()
    submitter_id = _optional_submitter_id(request, db)

    record = {
        "ticket_number": ticket_number,
        "name": inquiry.name.strip(),
        "email": inquiry.email.lower().strip(),
        "topic": inquiry.topic.strip(),
        "message": inquiry.message.strip(),
        "status": "new",
        "created_at": now_iso,
        "submitted_by_user_id": submitter_id,
    }

    log_path = _get_support_log_path()
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except Exception as exc:
        logger.error("Failed to append inquiry to disk log: %s", exc)

    logger.info("Persisted support inquiry %s", ticket_number)
    return InquiryResponse(
        ticket_number=ticket_number,
        status="received",
        name=record["name"],
        topic=record["topic"],
        created_at=now_iso,
    )


@router.get("/inquiries/{ticket_number}", response_model=InquiryDetailResponse)
def get_support_inquiry(ticket_number: str, actor: Actor):
    """Retrieve a support inquiry only for its authenticated submitter or authorized platform support."""
    is_support_admin = bool(getattr(actor, "is_superuser", False))
    if not _TICKET_RE.match(ticket_number):
        if is_support_admin:
            raise HTTPException(404, "Inquiry not found")
        raise HTTPException(403, "Not authorized to view this support inquiry")

    found_record: Optional[dict] = None
    log_path = _get_support_log_path()
    if log_path.is_file():
        with open(log_path, "r", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    if rec.get("ticket_number") == ticket_number:
                        found_record = rec
                except Exception:
                    continue

    # Uniform 403 for non-superusers prevents ticket enumeration and IDOR via guessed IDs.
    if not is_support_admin:
        if not found_record or found_record.get("submitted_by_user_id") != str(actor.id):
            raise HTTPException(403, "Not authorized to view this support inquiry")
    elif not found_record:
        raise HTTPException(404, "Inquiry not found")

    return InquiryDetailResponse(
        ticket_number=found_record["ticket_number"],
        status=found_record.get("status", "new"),
        name=found_record.get("name", ""),
        topic=found_record.get("topic", ""),
        message=found_record.get("message", ""),
        created_at=found_record.get("created_at", ""),
    )
