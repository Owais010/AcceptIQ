import re
import secrets
import uuid
from datetime import timedelta
import httpx
import pytest
from fastapi import HTTPException
from sqlmodel import Session, select
from app.core.db import engine
from app.models import User
from app.modules.organizations.models import ActionToken, AuditEvent, WebSession, now
from app.modules.organizations.service import digest, project_access
from tests.conftest import sign_in


def mail_token(email):
    messages = httpx.get("http://127.0.0.1:8025/api/v1/messages").json()["messages"]
    message = next(m for m in messages if any(r["Address"] == email for r in m["To"]))
    body = httpx.get(f"http://127.0.0.1:8025/api/v1/message/{message['ID']}").json()["Text"]
    return re.search(r"#token=([A-Za-z0-9_-]+)", body).group(1)


def test_cookie_revocation_and_csrf(client, identities):
    response = sign_in(client, identities)
    cookie = next(c for c in response.headers.get_list("set-cookie") if c.startswith("acceptiq_session="))
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "access_token" not in response.text
    token = client.cookies.get("acceptiq_session")
    assert client.get("/api/v1/auth/me").status_code == 200
    client.headers.pop("x-csrf-token")
    assert client.post("/api/v1/auth/logout").status_code == 403
    client.headers["x-csrf-token"] = client.cookies.get("acceptiq_csrf")
    assert client.post("/api/v1/auth/logout").status_code == 200
    client.cookies.set("acceptiq_session", token)
    assert client.get("/api/v1/auth/me").status_code == 401


@pytest.mark.parametrize("role", ["admin", "tester", "owner", "observer"])
def test_cross_tenant_objects_hidden(client, identities, role):
    sign_in(client, identities, role)
    assert client.get(f"/api/v1/projects/{identities['private']}").status_code == 404
    assert client.get(f"/api/v1/organizations/{identities['other_org']}/projects").status_code == 404
    assert client.get(f"/api/v1/projects/{identities['project']}").status_code == 200


@pytest.mark.parametrize("role", ["tester", "owner", "observer"])
def test_non_admin_cannot_create_invite_or_set_roles(client, identities, role):
    sign_in(client, identities, role)
    assert client.post(f"/api/v1/organizations/{identities['org']}/projects", json={"name": "New project", "key": "NEW"}).status_code == 403
    assert client.post(f"/api/v1/organizations/{identities['org']}/invitations", json={"email": "new@example.com", "project_id": identities["project"], "roles": ["owner"]}).status_code == 403
    assert client.put(f"/api/v1/projects/{identities['project']}/roles", json={"user_id": identities[role]["id"], "roles": ["owner"]}).status_code == 403


def test_admin_is_not_implicit_owner(identities):
    with Session(engine) as db:
        admin = db.get(User, uuid.UUID(identities["admin"]["id"]))
        with pytest.raises(HTTPException) as error:
            project_access(db, admin, uuid.UUID(identities["project"]), {"owner"})
        assert error.value.status_code == 403


def test_project_creation_duplicate_and_scope(client, identities):
    sign_in(client, identities)
    url = f"/api/v1/organizations/{identities['org']}/projects"
    body = {"name": "Payments", "key": "PAY", "staging_origin": "https://staging.example.com"}
    created = client.post(url, json=body)
    assert created.status_code == 201
    assert client.post(url, json=body).status_code == 409
    assert client.post(url, json={**body, "key": "BAD", "staging_origin": "javascript:alert(1)"}).status_code == 422
    assert client.post(url, json={**body, "key": "BAD", "organization_id": identities["other_org"]}).status_code == 422


def test_unassigned_project_not_listed(client, identities):
    sign_in(client, identities, "tester")
    assert client.get(f"/api/v1/projects/{identities['hidden']}").status_code == 404
    projects = client.get(f"/api/v1/organizations/{identities['org']}/projects").json()
    assert [p["id"] for p in projects] == [identities["project"]]


def test_real_mailpit_recovery_single_use_revokes_sessions(client, identities):
    sign_in(client, identities)
    email = identities["admin"]["email"]
    assert client.post("/api/v1/auth/recovery", json={"email": email}).status_code == 200
    token = mail_token(email)
    new_password = secrets.token_urlsafe(24)
    body = {"token": token, "password": new_password}
    assert client.post("/api/v1/auth/reset", json=body).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.post("/api/v1/auth/reset", json=body).status_code == 422
    assert client.post("/api/v1/auth/login", json={"email": email, "password": new_password}).status_code == 200


def test_real_mailpit_invitation_scoped_single_use(client, identities):
    sign_in(client, identities)
    email = f"invite-{uuid.uuid4().hex}@example.com"
    response = client.post(f"/api/v1/organizations/{identities['org']}/invitations", json={"email": email, "project_id": identities["project"], "roles": ["tester"]})
    assert response.status_code == 201
    assert response.json()["delivery_status"] == "provider_accepted"
    token = mail_token(email)
    body = {"token": token, "password": secrets.token_urlsafe(24), "full_name": "Invited tester"}
    assert client.post("/api/v1/auth/accept-invite", json=body).status_code == 200
    assert client.post("/api/v1/auth/accept-invite", json=body).status_code == 422
    assert client.post("/api/v1/auth/login", json={"email": email, "password": body["password"]}).status_code == 200
    me = client.get("/api/v1/auth/me").json()
    assert me["organizations"][0]["is_admin"] is False
    assert client.get(f"/api/v1/projects/{identities['private']}").status_code == 404


def test_expired_token_rejected(client, identities):
    token = secrets.token_urlsafe(48)
    with Session(engine) as db:
        db.add(ActionToken(kind="recovery", email=identities["admin"]["email"], token_hash=digest(token), expires_at=now() - timedelta(seconds=1)))
        db.commit()
    assert client.post("/api/v1/auth/reset", json={"token": token, "password": secrets.token_urlsafe(20)}).status_code == 422


def test_expired_session_rejected(client, identities):
    sign_in(client, identities)
    with Session(engine) as db:
        session = db.exec(select(WebSession)).one()
        session.expires_at = now() - timedelta(seconds=1)
        db.add(session)
        db.commit()
    assert client.get("/api/v1/auth/me").status_code == 401


def test_password_change_invalidates_all_sessions(client, identities):
    sign_in(client, identities)
    result = client.post("/api/v1/auth/change-password", json={"current_password": identities["password"], "password": secrets.token_urlsafe(24)})
    assert result.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401


def test_unauthenticated_and_origin_validation(client):
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "fake@example.com", "password": "incorrect"}, headers={"origin": "https://attacker.example"}).status_code == 403
    assert client.post("/api/v1/users/signup", json={}).status_code in {404, 405}
    assert client.get("/api/v1/users/").status_code == 404


def test_auth_rate_limit_and_safe_validation(client, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "TEST_RATE_LIMIT_LOGIN", None)
    for _ in range(10):
        assert client.post("/api/v1/auth/login", json={"email": "missing@example.com", "password": "incorrect"}).status_code == 401
    response = client.post("/api/v1/auth/login", json={"email": "missing@example.com", "password": "incorrect"})
    assert response.status_code == 429 and "Retry-After" in response.headers
    invalid = client.post("/api/v1/auth/login", json={"email": "bad", "password": "DO_NOT_REFLECT_THIS_SECRET"})
    assert invalid.status_code == 422 and "DO_NOT_REFLECT" not in invalid.text
    assert invalid.json()["request_id"]


def test_provider_failure_is_audited_not_fabricated(client, identities, monkeypatch):
    def unavailable(*args):
        raise HTTPException(503, "Email provider unavailable")
    monkeypatch.setattr("app.modules.organizations.routes.send_action_email", unavailable)
    result = client.post("/api/v1/auth/recovery", json={"email": identities["admin"]["email"]})
    assert result.status_code == 200  # Enumeration-safe, no delivery claim.
    with Session(engine) as db:
        assert db.exec(select(ActionToken)).first() is None
        assert db.exec(select(AuditEvent.action)).all() == ["auth.recovery_provider_failed"]


def test_rate_limit_override_strictly_forbidden_in_production(monkeypatch):
    import pytest
    from app.core.config import Settings
    # Attempting to set TEST_RATE_LIMIT_LOGIN in production must raise ValueError
    with pytest.raises(ValueError, match="strictly forbidden in non-development"):
        Settings(
            FASTAPI_ENV="production",
            SECRET_KEY="a" * 32,
            FRONTEND_HOST="https://acceptiq.example.com",
            FIRST_SUPERUSER="admin@example.com",
            FIRST_SUPERUSER_PASSWORD="valid_password_123",
            TEST_RATE_LIMIT_LOGIN=100
        )
    # In production without TEST_RATE_LIMIT_LOGIN, it succeeds
    prod_settings = Settings(
        FASTAPI_ENV="production",
        SECRET_KEY="a" * 32,
        FRONTEND_HOST="https://acceptiq.example.com",
        FIRST_SUPERUSER="admin@example.com",
        FIRST_SUPERUSER_PASSWORD="valid_password_123",
        TEST_RATE_LIMIT_LOGIN=None
    )
    assert prod_settings.TEST_RATE_LIMIT_LOGIN is None

