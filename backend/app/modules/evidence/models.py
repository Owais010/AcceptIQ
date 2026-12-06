import uuid
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from sqlalchemy import Column, DateTime, Index, JSON, String, Text, Boolean, Integer
from sqlmodel import Field, SQLModel

def utc_now() -> datetime:
    return datetime.now(timezone.utc)

class ExecutionSession(SQLModel, table=True):
    __table_args__ = (
        Index("ix_executionsession_assignment_started", "assignment_id", "started_at"),
    )
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    assignment_id: uuid.UUID = Field(foreign_key="assignment.id", index=True, nullable=False)
    tester_id: uuid.UUID = Field(foreign_key="user.id", index=True, nullable=False)
    release_id: uuid.UUID = Field(foreign_key="releasecycle.id", index=True, nullable=False)
    build_id: str = Field(max_length=100, index=True, nullable=False)
    token_hash: str = Field(max_length=64, index=True, nullable=False)
    launch_token_consumed_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True), nullable=True)
    browser_token_hash: Optional[str] = Field(default=None, max_length=64, index=True, nullable=True)
    consent_given: bool = Field(default=False)
    is_demo_fixture: bool = Field(default=False)
    status: str = Field(default="active", max_length=50)  # active, submitted, expired, cancelled
    achieved_assurance_level: str = Field(default="none", max_length=10)  # none, L1, L2, L3, L4
    verification_status: str = Field(default="no_evidence", max_length=50)  # no_evidence, pending_review, verified, insufficient, inconsistent, superseded
    verification_reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    started_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
    expires_at: datetime = Field(sa_type=DateTime(timezone=True), nullable=False)
    completed_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))

class EvidenceEvent(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    session_id: uuid.UUID = Field(foreign_key="executionsession.id", index=True, nullable=False)
    event_id: str = Field(max_length=150, unique=True, index=True, nullable=False)
    source: str = Field(max_length=50)  # browser, backend_service
    event_type: str = Field(max_length=100, index=True, nullable=False)
    trust_tier: str = Field(max_length=50, nullable=False)  # browser_untrusted, authenticated_backend
    occurred_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
    payload: Dict[str, Any] = Field(default={}, sa_column=Column(JSON, nullable=False))
    hash: str = Field(max_length=64, nullable=False)
    created_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))

class EvidenceArtifact(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    session_id: uuid.UUID = Field(foreign_key="executionsession.id", index=True, nullable=False)
    filename: str = Field(max_length=255, nullable=False)
    content_type: str = Field(max_length=100, nullable=False)
    file_size: int = Field(nullable=False)
    sha256: str = Field(max_length=64, index=True, nullable=False)
    storage_path: str = Field(max_length=1000, nullable=False)
    is_reviewed: bool = Field(default=False)
    reviewed_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    reviewed_by: Optional[uuid.UUID] = Field(default=None, foreign_key="user.id", nullable=True)
    review_notes: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
