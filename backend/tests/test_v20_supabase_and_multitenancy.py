import uuid
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.main import app
from app.core.config import settings
from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole
from app.core.storage import get_tenant_storage_path, StorageService, BUCKET_DOCUMENTS, BUCKET_EVIDENCE, BUCKET_REPORTS
from app.core.supabase import get_or_create_supabase_user


@pytest.fixture
def client():
    return TestClient(app)


def test_tenant_storage_path_isolation():
    org_id = str(uuid.uuid4())
    proj_id = str(uuid.uuid4())
    res_id = str(uuid.uuid4())
    filename = "test specification document.pdf"

    path = get_tenant_storage_path(org_id, proj_id, res_id, filename)
    assert path.startswith(f"{org_id}/{proj_id}/{res_id}/")
    assert " " not in path
    assert path.endswith("test_specification_document.pdf")


def test_self_service_user_and_org_provisioning():
    with Session(engine) as session:
        fake_sub = str(uuid.uuid4())
        fake_email = f"user_{fake_sub[:8]}@enterprise.example"
        payload = {
            "sub": fake_sub,
            "email": fake_email,
            "user_metadata": {"full_name": "Dr. Sarah Chen"}
        }

        user = get_or_create_supabase_user(session, payload)
        assert user is not None
        assert user.email == fake_email
        assert user.supabase_uid == fake_sub
        assert user.full_name == "Dr. Sarah Chen"

        # Verify automated organization and admin membership provisioning
        membership = session.exec(
            select(Membership).where(Membership.user_id == user.id, Membership.active == True)
        ).first()
        assert membership is not None
        assert membership.is_admin is True

        org = session.get(Organization, membership.organization_id)
        assert org is not None
        assert "Sarah Chen" in org.name


def test_cross_tenant_isolation(client):
    # Register/login user A
    u1_email = f"alice_{uuid.uuid4().hex[:6]}@domain.example"
    r1 = client.post("/api/v1/auth/signup", json={
        "email": u1_email,
        "password": "Password123!@#",
        "full_name": "Alice Admin",
        "organization_name": "Alice Enterprises"
    })
    assert r1.status_code == 201
    csrf1 = client.cookies.get("acceptiq_csrf")

    # Alice creates a project
    with Session(engine) as session:
        alice = session.exec(select(User).where(User.email == u1_email)).first()
        alice_mem = session.exec(select(Membership).where(Membership.user_id == alice.id)).first()
        alice_org_id = alice_mem.organization_id

    p_resp = client.post(
        f"/api/v1/organizations/{alice_org_id}/projects",
        json={"name": "Alice Secret Project", "key": "ALICE01", "description": "Confidential"},
        headers={"X-CSRF-Token": csrf1}
    )
    assert p_resp.status_code == 201
    alice_proj_id = p_resp.json()["id"]

    # Register user B in another client session
    client_b = TestClient(app)
    u2_email = f"bob_{uuid.uuid4().hex[:6]}@domain.example"
    r2 = client_b.post("/api/v1/auth/signup", json={
        "email": u2_email,
        "password": "Password123!@#",
        "full_name": "Bob Builder",
        "organization_name": "Bob Builders"
    })
    assert r2.status_code == 201
    csrf2 = client_b.cookies.get("acceptiq_csrf")

    # Bob attempts to read Alice's project -> MUST be 404/403 blocked!
    blocked = client_b.get(f"/api/v1/projects/{alice_proj_id}")
    assert blocked.status_code in (403, 404)

    # Bob attempts to list Alice's organization projects -> MUST be 404/403 blocked!
    blocked_list = client_b.get(f"/api/v1/organizations/{alice_org_id}/projects")
    assert blocked_list.status_code in (403, 404)


def test_self_service_organization_creation(client):
    email = f"founder_{uuid.uuid4().hex[:6]}@start.example"
    client.post("/api/v1/auth/signup", json={
        "email": email,
        "password": "Password123!@#",
        "full_name": "Founder Fran"
    })
    csrf = client.cookies.get("acceptiq_csrf")

    new_org_resp = client.post(
        "/api/v1/organizations",
        json={"name": "Second Venture Inc"},
        headers={"X-CSRF-Token": csrf}
    )
    assert new_org_resp.status_code == 201
    org_data = new_org_resp.json()
    assert org_data["name"] == "Second Venture Inc"
    assert org_data["is_admin"] is True

    # User's /auth/me should now reflect both organizations
    me_resp = client.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    org_names = [o["name"] for o in me_resp.json()["organizations"]]
    assert "Second Venture Inc" in org_names
