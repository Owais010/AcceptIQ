import uuid
from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import Column, String, Text, DateTime, JSON
from sqlmodel import Field, SQLModel

def utc_now() -> datetime:
    return datetime.now(timezone.utc)

class ApprovalRecord(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    release_id: uuid.UUID = Field(foreign_key="releasecycle.id", index=True, nullable=False)
    approver_id: uuid.UUID = Field(foreign_key="user.id", index=True, nullable=False)
    action: str = Field(max_length=50, nullable=False)  # approved, rejected
    statement: str = Field(default="", sa_column=Column(Text, nullable=False))
    canonical_digest: str = Field(default="", max_length=64, index=True)
    report_path: Optional[str] = Field(default=None, max_length=1000)
    version: int = Field(default=1, nullable=False)
    is_demo_fixture: bool = Field(default=False)
    metrics_snapshot: Optional[dict] = Field(default=None, sa_column=Column(JSON, nullable=True))
    created_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
