import uuid
from datetime import datetime, timezone
from typing import Optional, Dict, Any
from sqlalchemy import Column, JSON, String, Text, Integer, DateTime, UniqueConstraint
from sqlmodel import Field, SQLModel

def utc_now() -> datetime:
    return datetime.now(timezone.utc)

class IssueRecord(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    release_id: uuid.UUID = Field(foreign_key="releasecycle.id", index=True, nullable=False)
    item_id: Optional[uuid.UUID] = Field(default=None, foreign_key="checklistitem.id", index=True)
    assignment_id: Optional[uuid.UUID] = Field(default=None, foreign_key="assignment.id", index=True)
    session_id: Optional[uuid.UUID] = Field(default=None, foreign_key="executionsession.id", index=True)
    reporter_id: uuid.UUID = Field(foreign_key="user.id", index=True, nullable=False)
    
    title: str = Field(max_length=255, nullable=False)
    description: str = Field(default="", sa_column=Column(Text, nullable=False))
    severity: str = Field(default="major", max_length=50)  # critical, major, minor, trivial
    status: str = Field(default="open", max_length=50)  # open, syncing, synced, sync_failed, resolved, closed
    
    external_system: str = Field(default="jira", max_length=50)
    external_key: Optional[str] = Field(default=None, max_length=100, index=True)
    external_url: Optional[str] = Field(default=None, max_length=500)
    
    sync_attempts: int = Field(default=0)
    last_sync_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    sync_metadata: Dict[str, Any] = Field(default={}, sa_column=Column(JSON, nullable=False))
    
    created_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
    updated_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))

class ReminderDispatch(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("release_id", "recipient_id", "tier", name="unique_release_recipient_tier"),)
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    release_id: uuid.UUID = Field(foreign_key="releasecycle.id", index=True, nullable=False)
    recipient_id: uuid.UUID = Field(foreign_key="user.id", index=True, nullable=False)
    tier: str = Field(max_length=50, nullable=False)  # 72h, 24h, 4h, overdue
    dispatched_at: datetime = Field(default_factory=utc_now, sa_type=DateTime(timezone=True))
