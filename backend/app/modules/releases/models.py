import uuid
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from sqlalchemy import Column, JSON, String, Text, Boolean, Integer, DateTime, UniqueConstraint, Index, text
from sqlmodel import Field, SQLModel

def utc_now() -> datetime:
    return datetime.now(timezone.utc)

class ReleaseCycle(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("project_id", "environment", "build_id", name="unique_project_env_build"),)
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(foreign_key="project.id", index=True, nullable=False)
    environment: str = Field(default="staging", max_length=50)
    build_id: str = Field(max_length=100, index=True, nullable=False)
    commit_sha: str = Field(default="", max_length=100)
    event_id: str = Field(max_length=150, unique=True, index=True, nullable=False)
    source: str = Field(default="manual-registration", max_length=100)
    document_version_id: Optional[uuid.UUID] = Field(default=None, foreign_key="documentversion.id")
    status: str = Field(default="awaiting_requirements", max_length=50)  # awaiting_requirements, generating, draft_review, active, ready, approved, rejected, superseded
    is_demo_fixture: bool = Field(default=False)
    deadline: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    created_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))

class ChecklistVersion(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    release_id: uuid.UUID = Field(foreign_key="releasecycle.id", index=True, nullable=False)
    version_number: int = Field(default=1)
    is_published: bool = Field(default=False)
    content_digest: Optional[str] = Field(default=None, max_length=64)
    items_snapshot: Optional[List[Dict[str, Any]]] = Field(default=None, sa_column=Column(JSON, nullable=True))
    published_by: Optional[uuid.UUID] = Field(default=None, foreign_key="user.id")
    published_at: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True))
    created_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))

class ChecklistItem(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    checklist_version_id: uuid.UUID = Field(foreign_key="checklistversion.id", index=True, nullable=False)
    criterion_key: str = Field(max_length=50, index=True, nullable=False)
    criterion_id: Optional[uuid.UUID] = Field(default=None, foreign_key="acceptancecriterion.id")
    title: str = Field(max_length=255, nullable=False)
    purpose: str = Field(default="", sa_column=Column(Text, nullable=False))
    preconditions: str = Field(default="", sa_column=Column(Text, nullable=False))
    steps: List[str] = Field(default=[], sa_column=Column(JSON, nullable=False))
    expected_outcome: str = Field(sa_column=Column(Text, nullable=False))
    is_mandatory: bool = Field(default=True)
    min_assurance_level: str = Field(default="L4", max_length=10)  # L1, L2, L3, L4
    verification_rule: Optional[Dict[str, Any]] = Field(default=None, sa_column=Column(JSON, nullable=True))
    boundary_case: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))

class Assignment(SQLModel, table=True):
    __table_args__ = (Index('unique_active_release_item_tester', 'release_id', 'item_id', 'tester_id',
        unique=True, postgresql_where=text("status <> 'removed'"), sqlite_where=text("status <> 'removed'")),)
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    release_id: uuid.UUID = Field(foreign_key="releasecycle.id", index=True, nullable=False)
    item_id: uuid.UUID = Field(foreign_key="checklistitem.id", index=True, nullable=False)
    tester_id: uuid.UUID = Field(foreign_key="user.id", index=True, nullable=False)
    is_required: bool = Field(default=True)
    status: str = Field(default="not_started", max_length=50)  # not_started, in_progress, passed, failed, blocked
    notes: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    updated_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
    created_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))

class JobOutbox(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    kind: str = Field(max_length=100, index=True, nullable=False)
    idempotency_key: str = Field(max_length=255, unique=True, index=True, nullable=False)
    payload: Dict[str, Any] = Field(default={}, sa_column=Column(JSON, nullable=False))
    status: str = Field(default="queued", max_length=50, index=True)  # queued, running, succeeded, retrying, dead_letter
    attempts: int = Field(default=0)
    max_attempts: int = Field(default=5)
    lease_until: Optional[datetime] = Field(default=None, sa_type=DateTime(timezone=True), index=True)
    locked_by: Optional[str] = Field(default=None, max_length=100)
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
