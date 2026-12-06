import uuid
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
from sqlalchemy import Column, JSON, String, Text, Boolean, Integer, ForeignKey, UniqueConstraint
from sqlmodel import Field, SQLModel, Relationship

def utc_now() -> datetime:
    return datetime.now(timezone.utc)

class Document(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(foreign_key="project.id", index=True, nullable=False)
    parent_document_id: Optional[uuid.UUID] = Field(default=None, foreign_key="document.id")
    filename: str = Field(max_length=255, nullable=False)
    content_type: str = Field(max_length=100, nullable=False)
    file_size: int = Field(nullable=False)
    sha256: str = Field(max_length=64, index=True, nullable=False)
    storage_path: str = Field(max_length=1000, nullable=False)
    status: str = Field(default="uploaded", max_length=50)  # uploaded, parsing, parsed, failed, approved
    parser_version: str = Field(default="native-text-1.0", max_length=100)
    page_count: int = Field(default=1)
    extracted_text: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    provenance_map: Optional[Dict[str, Any]] = Field(default=None, sa_column=Column(JSON, nullable=True))
    security_flags: Optional[List[str]] = Field(default=None, sa_column=Column(JSON, nullable=True))
    error_message: Optional[str] = Field(default=None, max_length=1000)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

class DocumentVersion(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    document_id: uuid.UUID = Field(foreign_key="document.id", index=True, nullable=False)
    version_number: int = Field(default=1, nullable=False)
    sha256: str = Field(max_length=64, nullable=False)
    content_digest: Optional[str] = Field(default=None, max_length=64)
    is_approved: bool = Field(default=False)
    approved_by: Optional[uuid.UUID] = Field(default=None, foreign_key="user.id")
    approved_at: Optional[datetime] = Field(default=None)
    criteria_snapshot: Optional[List[Dict[str, Any]]] = Field(default=None, sa_column=Column(JSON, nullable=True))
    created_at: datetime = Field(default_factory=utc_now)

class AcceptanceCriterion(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    document_id: uuid.UUID = Field(foreign_key="document.id", index=True, nullable=False)
    project_id: uuid.UUID = Field(foreign_key="project.id", index=True, nullable=False)
    key: str = Field(max_length=50, index=True, nullable=False)  # e.g. AC-01
    title: str = Field(max_length=255, nullable=False)
    criterion_text: str = Field(sa_column=Column(Text, nullable=False))
    source_location: str = Field(max_length=255, nullable=False)  # e.g. Section 4.1, Page 3
    source_excerpt: str = Field(sa_column=Column(Text, nullable=False))
    is_mandatory: bool = Field(default=True)
    ambiguity: str = Field(default="clear", max_length=50)  # clear, ambiguous, contradictory
    missing_details: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    status: str = Field(default="draft", max_length=50)  # draft, reviewed, approved, rejected
    version_number: int = Field(default=1)
    reviewed_by: Optional[uuid.UUID] = Field(default=None, foreign_key="user.id")
    reviewed_at: Optional[datetime] = Field(default=None)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

class AIExtractionCache(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint("organization_id", "document_sha256", "model", "prompt_version", name="uq_ai_cache_entry"),
    )
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    organization_id: uuid.UUID = Field(index=True, nullable=False)
    project_id: uuid.UUID = Field(index=True, nullable=False)
    document_sha256: str = Field(max_length=64, index=True, nullable=False)
    provider: str = Field(max_length=50, nullable=False)
    model: str = Field(max_length=100, nullable=False)
    prompt_version: str = Field(max_length=50, nullable=False)
    criteria_json: List[Dict[str, Any]] = Field(sa_column=Column(JSON, nullable=False))
    chunks_processed: int = Field(default=1)
    total_neurons: int = Field(default=0)
    total_tokens: int = Field(default=0)
    created_at: datetime = Field(default_factory=utc_now)

class AIQuotaLedger(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint("organization_id", "period", name="uq_ai_quota_period"),
    )
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    organization_id: uuid.UUID = Field(index=True, nullable=False)
    period: str = Field(max_length=40, index=True, nullable=False)  # "YYYY-MM-DD" or "global-YYYY-MM-DD"
    requests_completed: int = Field(default=0)
    requests_reserved: int = Field(default=0)
    neurons_consumed: int = Field(default=0)
    neurons_reserved: int = Field(default=0)
    tokens_input: int = Field(default=0)
    tokens_output: int = Field(default=0)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
