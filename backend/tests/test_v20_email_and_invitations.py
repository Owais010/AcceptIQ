import uuid
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.main import app
from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole, ActionToken, WebSession
from app.modules.organizations.service import digest


@pytest.fixture
def client():
    return TestClient(app)


def test_invitation_issuance_and_acceptance(client):
    admin_email = f"orgadmin_{uuid.uuid4().hex[:6]}@domain.example"
    client.post("/api/v1/auth/signup", json={
        "email": admin_email,
        "password": "Password123!@#",
        "full_name": "Org Admin",
        "organization_name": "Acme SaaS"
    })
    csrf = client.cookies.get("acceptiq_csrf")

    with Session(engine) as session:
        user = session.exec(select(User).where(User.email == admin_email)).first()
        mem = session.exec(select(Membership).where(Membership.user_id == user.id)).first()
        org_id = mem.organization_id

    # Create project
    p_resp = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={"name": "Core Service", "key": f"CS{uuid.uuid4().hex[:4].upper()}", "description": "Core"},
        headers={"X-CSRF-Token": csrf}
    )
    assert p_resp.status_code == 201
    project_id = p_resp.json()["id"]

    # Issue invitation
    invitee_email = f"tester_{uuid.uuid4().hex[:6]}@target.example"
    inv_resp = client.post(
        f"/api/v1/organizations/{org_id}/invitations",
        json={"email": invitee_email, "project_id": project_id, "roles": ["tester", "pm"]},
        headers={"X-CSRF-Token": csrf}
    )
    assert inv_resp.status_code == 201
    inv_data = inv_resp.json()
    assert inv_data["message"] == "Invitation created"
    assert inv_data["delivery_status"] in ("pending_smtp_configuration", "provider_accepted")
    token = inv_data.get("invitation_token")
    if not token:
        from tests.test_foundation import mail_token
        token = mail_token(invitee_email)
    assert token is not None

    # Check ActionToken in DB
    with Session(engine) as session:
        token_hash = digest(token)
        act_token = session.exec(select(ActionToken).where(ActionToken.token_hash == token_hash)).first()
        assert act_token is not None
        assert act_token.kind == "invite"
        assert act_token.consumed is False
        assert act_token.email == invitee_email

    # Accept invitation as new user
    client_invitee = TestClient(app)
    accept_resp = client_invitee.post(
        "/api/v1/auth/accept-invite",
        json={
            "token": token,
            "password": "NewTesterPassword123!@#",
            "full_name": "Bob Tester"
        }
    )
    assert accept_resp.status_code == 200
    assert accept_resp.json()["message"] == "Invitation accepted. You can now sign in."

    # Verify membership and roles in DB
    with Session(engine) as session:
        new_user = session.exec(select(User).where(User.email == invitee_email)).first()
        assert new_user is not None
        new_mem = session.exec(select(Membership).where(Membership.user_id == new_user.id, Membership.organization_id == org_id)).first()
        assert new_mem is not None
        roles = session.exec(select(ProjectRole).where(ProjectRole.user_id == new_user.id, ProjectRole.project_id == uuid.UUID(project_id))).all()
        role_names = {r.role for r in roles}
        assert "tester" in role_names
        assert "pm" in role_names

    # Sign in as new user
    login_resp = client_invitee.post("/api/v1/auth/login", json={
        "email": invitee_email,
        "password": "NewTesterPassword123!@#"
    })
    assert login_resp.status_code == 200
    me_resp = client_invitee.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == invitee_email


def test_password_recovery_and_session_revocation(client):
    user_email = f"user_{uuid.uuid4().hex[:6]}@domain.example"
    initial_pass = "InitialPassword123!@#"
    client.post("/api/v1/auth/signup", json={
        "email": user_email,
        "password": initial_pass,
        "full_name": "Password User"
    })
    csrf = client.cookies.get("acceptiq_csrf")

    # Request password recovery
    req_resp = client.post("/api/v1/auth/recovery", json={"email": user_email})
    assert req_resp.status_code == 200

    # Retrieve recovery token directly from DB
    with Session(engine) as session:
        rec_token = session.exec(
            select(ActionToken)
            .where(ActionToken.email == user_email, ActionToken.kind == "recovery", ActionToken.consumed == False)
            .order_by(ActionToken.expires_at.desc())
        ).first()
        assert rec_token is not None

    # Test reset with invalid token
    client2 = TestClient(app)
    bad_reset = client2.post("/api/v1/auth/reset", json={
        "token": "invalid_nonexistent_token_string_12345678901234567890",
        "password": "BrandNewPassword123!@#"
    })
    assert bad_reset.status_code == 422
