import uuid
from datetime import UTC, datetime
from sqlalchemy import Column, DateTime, Index, UniqueConstraint, CheckConstraint, JSON
from sqlmodel import Field, SQLModel


def now() -> datetime:
    return datetime.now(UTC)


class Organization(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(max_length=120)
    owner_id: uuid.UUID | None = Field(default=None, foreign_key="user.id", index=True)
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))


class Membership(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),)
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    organization_id: uuid.UUID = Field(foreign_key="organization.id", index=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", index=True)
    is_admin: bool = False
    active: bool = True


class Project(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("organization_id", "key"),)
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    organization_id: uuid.UUID = Field(foreign_key="organization.id", index=True)
    name: str = Field(max_length=120)
    key: str = Field(max_length=20)
    description: str = Field(default="", max_length=1000)
    staging_origin: str = Field(default="http://localhost:4173", max_length=300)
    backend_signing_secret: str | None = Field(default=None, max_length=128)
    webhook_secret: str | None = Field(default=None, max_length=128)
    ai_processing_authorized: bool = Field(default=False)
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))


class ProjectRole(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("project_id", "user_id", "role"),
        CheckConstraint("role IN ('ba','pm','tester','owner','observer')", name="project_role_allowed"))
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    project_id: uuid.UUID = Field(foreign_key="project.id", index=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", index=True)
    role: str = Field(max_length=20)


class WebSession(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    user_id: uuid.UUID = Field(foreign_key="user.id", index=True)
    token_hash: str = Field(unique=True, index=True, max_length=64)
    csrf_hash: str = Field(max_length=64)
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
    revoked: bool = False
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))


class ActionToken(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    token_hash: str = Field(unique=True, index=True, max_length=64)
    kind: str = Field(max_length=20)
    email: str = Field(max_length=255)
    organization_id: uuid.UUID | None = Field(default=None, foreign_key="organization.id")
    project_id: uuid.UUID | None = Field(default=None, foreign_key="project.id")
    roles: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
    consumed: bool = False


class AuditEvent(SQLModel, table=True):
    __table_args__ = (
        Index("ix_auditevent_action_object_created", "action", "object_id", "created_at"),
        Index("ix_auditevent_org_created", "organization_id", "created_at"),
    )
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    organization_id: uuid.UUID | None = Field(default=None, foreign_key="organization.id", index=True)
    project_id: uuid.UUID | None = Field(default=None, foreign_key="project.id", index=True)
    actor_id: uuid.UUID | None = Field(default=None, foreign_key="user.id")
    action: str = Field(max_length=100)
    object_id: str = Field(default="", max_length=100)
    details: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    created_at: datetime = Field(default_factory=now, sa_type=DateTime(timezone=True))


class RateBucket(SQLModel, table=True):
    key: str = Field(primary_key=True, max_length=64)
    count: int = 0
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
