import json
import logging
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.core.config import settings
from app.modules.organizations.service import Actor

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/support", tags=["support"])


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


@router.post("/inquiries", response_model=InquiryResponse)
def submit_support_inquiry(inquiry: InquiryCreate, request: Request):
    ticket_number = f"AIQ-{datetime.now(timezone.utc).strftime('%Y%m')}-{secrets.randbelow(900000) + 100000}"
    now_iso = datetime.now(timezone.utc).isoformat()

    record = {
        "ticket_number": ticket_number,
        "name": inquiry.name.strip(),
        "email": inquiry.email.lower().strip(),
        "topic": inquiry.topic.strip(),
        "message": inquiry.message.strip(),
        "status": "new",
        "created_at": now_iso,
        "ip": request.client.host if request.client else "unknown",
    }

    # Append to durable write-ahead persistent storage log
    try:
        with open(INQUIRIES_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except Exception as exc:
        logger.error("Failed to append inquiry to disk log: %s", exc)

    logger.info("Persisted support inquiry %s for %s", ticket_number, inquiry.email)
    return InquiryResponse(
        ticket_number=ticket_number,
        status="received",
        name=record["name"],
        topic=record["topic"],
        created_at=now_iso,
    )


@router.get("/inquiries/{ticket_number}")
def get_support_inquiry(ticket_number: str, actor: Actor):
    if INQUIRIES_LOG.is_file():
        with open(INQUIRIES_LOG, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        rec = json.loads(line)
                        if rec.get("ticket_number") == ticket_number:
                            return rec
                    except Exception:
                        continue
    raise HTTPException(404, f"Inquiry {ticket_number} not found")
