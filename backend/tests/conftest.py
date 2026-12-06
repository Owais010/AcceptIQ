import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
import secrets
import uuid

import pytest
from dotenv import dotenv_values
from sqlalchemy.dialects.sqlite.base import SQLiteCompiler

# Enable SQLite to safely ignore FOR UPDATE row locks in test isolation
SQLiteCompiler.for_update = lambda self, select, **kw: ""

# Never load customer env files in destructive test fixtures.
from tests.safety import prepare_environment, verify_engine
prepare_environment()
from app.core import config as app_config
app_config.settings = app_config.Settings(
    _env_file=None,
    **{key: os.environ[key] for key in app_config.Settings.model_fields if key in os.environ},
    EMAILS_FROM_EMAIL="qa@example.com",
)

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, SQLModel
from app.main import app
from app.core.db import engine
from app.core.security import get_password_hash
from app.models import User
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole
from app.modules.organizations.service import _IN_MEMORY_RATE_BUCKETS
import app.modules.organizations.service as org_service
from tests.mock_mailpit import start_mock_mailpit, clear_messages, is_port_in_use


@pytest.fixture(scope="session", autouse=True)
def mailpit_service():
    if is_port_in_use(1025) or is_port_in_use(8025):
        raise RuntimeError("Test mail ports are occupied; refusing to reuse an unowned SMTP/HTTP service")
    smtp_srv, http_srv = start_mock_mailpit()
    yield
    if smtp_srv:
        try:
            smtp_srv.shutdown()
        except Exception:
            pass
    if http_srv:
        try:
            http_srv.shutdown()
        except Exception:
            pass


@pytest.fixture(scope="session", autouse=True)
def migrated():
    verify_engine(engine)
    db_url = str(engine.url)
    if "sqlite" in db_url:
        SQLModel.metadata.create_all(engine)
    else:
        assert engine.url.database == "acceptiq_test"
        ini_path = Path(__file__).resolve().parents[1] / "alembic.ini"
        config = Config(str(ini_path))
        config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "app" / "alembic"))
        command.upgrade(config, "head")


@pytest.fixture(autouse=True)
def clean_database(migrated):
    verify_engine(engine)
    db_url = str(engine.url)
    _IN_MEMORY_RATE_BUCKETS.clear()
    org_service._DB_CONNECT_FAILED_UNTIL = 0.0
    clear_messages()
    with engine.begin() as connection:
        if "sqlite" in db_url:
            for table in reversed(SQLModel.metadata.sorted_tables):
                connection.execute(table.delete())
        else:
            assert engine.url.database == "acceptiq_test"
            names = ",".join('"' + t.name + '"' for t in SQLModel.metadata.sorted_tables)
            connection.execute(text(f"TRUNCATE {names} CASCADE"))


@pytest.fixture
def client():
    with TestClient(app) as value:
        yield value


@pytest.fixture
def identities():
    password = secrets.token_urlsafe(24)
    with Session(engine) as db:
        org = Organization(name="Synthetic Acme")
        other = Organization(name="Synthetic Other")
        db.add_all([org, other])
        db.flush()
        project = Project(name="Checkout", key="SHOP", organization_id=org.id)
        private = Project(name="Private", key="OTHER", organization_id=other.id)
        hidden = Project(name="Restricted", key="HIDDEN", organization_id=org.id)
        db.add_all([project, private, hidden])
        db.flush()
        result = {"org": str(org.id), "other_org": str(other.id), "project": str(project.id), "private": str(private.id), "hidden": str(hidden.id), "password": password}
        for name, role in [("admin", "pm"), ("tester", "tester"), ("owner", "owner"), ("observer", "observer")]:
            user = User(email=f"{name}-{uuid.uuid4().hex[:10]}@example.com", hashed_password=get_password_hash(password), full_name=name)
            db.add(user)
            db.flush()
            db.add(Membership(organization_id=org.id, user_id=user.id, is_admin=name == "admin"))
            db.add(ProjectRole(project_id=project.id, user_id=user.id, role=role))
            result[name] = {"id": str(user.id), "email": user.email}
        db.commit()
        return result


def sign_in(client, identities, name="admin"):
    response = client.post("/api/v1/auth/login", json={"email": identities[name]["email"], "password": identities["password"]})
    assert response.status_code == 200, response.text
    client.headers["x-csrf-token"] = client.cookies.get("acceptiq_csrf")
    return response
