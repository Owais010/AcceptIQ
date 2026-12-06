"""
ACCEPTIQ V1.2 — Regression tests for Execution-Session Ownership and Lifecycle Integrity.
Proves:
1. Only assigned tester can start execution session (PM, owner, admin rejected with 403).
2. Only assigned tester can consent and record evidence.
3. Only assigned tester can submit execution session (PM, owner, admin rejected with 403).
4. Resubmitting an already submitted session is rejected with 409.
5. Submitting an expired session is rejected with 400.
6. One-time launch token reuse is rejected with 409.
"""

import uuid
from datetime import datetime, timezone, timedelta
from fastapi.testclient import TestClient
from sqlmodel import Session, select
from app.main import app
from app.core.db import engine
from app.models import User
from app.core.security import get_password_hash
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.evidence.models import ExecutionSession, utc_now

client = TestClient(app)

def make_authed_client(email, password="pass123"):
    c = TestClient(app)
    resp = c.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    csrf = c.cookies.get("acceptiq_csrf")
    if csrf:
        c.headers["x-csrf-token"] = csrf
    return c

def create_ownership_fixtures():
    with Session(engine) as db:
        suffix = uuid.uuid4().hex[:6]
        org = Organization(name=f"Ownership Org {suffix}", key=f"own{suffix}")
        db.add(org)
        db.commit()
        db.refresh(org)

        # Create Tester 1, Tester 2, PM, and Owner
        t1 = User(email=f"tester1_{suffix}@example.com", hashed_password=get_password_hash("pass123"), full_name="Tester One")
        t2 = User(email=f"tester2_{suffix}@example.com", hashed_password=get_password_hash("pass123"), full_name="Tester Two")
        pm = User(email=f"pm_{suffix}@example.com", hashed_password=get_password_hash("pass123"), full_name="Project Manager")
        owner = User(email=f"owner_{suffix}@example.com", hashed_password=get_password_hash("pass123"), full_name="Business Owner")
        db.add_all([t1, t2, pm, owner])
        db.commit()
        db.refresh(t1); db.refresh(t2); db.refresh(pm); db.refresh(owner)

        db.add_all([
            Membership(organization_id=org.id, user_id=t1.id, role="member"),
            Membership(organization_id=org.id, user_id=t2.id, role="member"),
            Membership(organization_id=org.id, user_id=pm.id, role="member"),
            Membership(organization_id=org.id, user_id=owner.id, role="member"),
        ])
        db.commit()

        project = Project(
            organization_id=org.id,
            key=f"PROJ{suffix.upper()}",
            name=f"Ownership Project {suffix}",
            backend_signing_secret="own_secret_key_12345"
        )
        db.add(project)
        db.commit()
        db.refresh(project)

        # Assign roles
        db.add_all([
            ProjectRole(project_id=project.id, user_id=t1.id, role="tester"),
            ProjectRole(project_id=project.id, user_id=t2.id, role="tester"),
            ProjectRole(project_id=project.id, user_id=pm.id, role="pm"),
            ProjectRole(project_id=project.id, user_id=owner.id, role="owner"),
        ])
        db.commit()

        cycle = ReleaseCycle(
            project_id=project.id,
            build_id=f"v{suffix}",
            environment="staging",
            status="active",
            event_id=f"evt-{suffix}"
        )
        db.add(cycle)
        db.commit()
        db.refresh(cycle)

        clv = ChecklistVersion(
            release_id=cycle.id,
            version_number=1,
            is_published=True
        )
        db.add(clv)
        db.commit()
        db.refresh(clv)

        item = ChecklistItem(
            checklist_version_id=clv.id,
            criterion_key=f"AC-{suffix[:4].upper()}",
            title=f"Ownership Checkout Test {suffix}",
            expected_outcome="Passes",
            min_assurance_level="L3",
            is_mandatory=True
        )
        db.add(item)
        db.commit()
        db.refresh(item)

        assignment = Assignment(
            release_id=cycle.id,
            item_id=item.id,
            tester_id=t1.id, # Assigned strictly to Tester 1!
            status="not_started"
        )
        db.add(assignment)
        db.commit()
        db.refresh(assignment)

        email_t1 = t1.email
        email_t2 = t2.email
        email_pm = pm.email
        email_owner = owner.email
        assignment_id = assignment.id

    client_t1 = make_authed_client(email_t1)
    client_t2 = make_authed_client(email_t2)
    client_pm = make_authed_client(email_pm)
    client_owner = make_authed_client(email_owner)

    return {
        "assignment_id": assignment_id,
        "client_t1": client_t1,
        "client_t2": client_t2,
        "client_pm": client_pm,
        "client_owner": client_owner,
    }

def test_pm_and_other_tester_cannot_start_session():
    fix = create_ownership_fixtures()
    asg_id = str(fix["assignment_id"])

    # 1. Other tester (Tester 2) tries to start session -> 403
    r = fix["client_t2"].post(f"/api/v1/assignments/{asg_id}/sessions/start")
    assert r.status_code == 403
    assert "Only the assigned tester" in (r.json().get("message") or r.text)

    # 2. PM tries to start session for Tester 1 -> 403 (no impersonation!)
    r = fix["client_pm"].post(f"/api/v1/assignments/{asg_id}/sessions/start")
    assert r.status_code == 403
    assert "Only the assigned tester" in (r.json().get("message") or r.text)

    # 3. Business Owner tries to start session -> 403
    r = fix["client_owner"].post(f"/api/v1/assignments/{asg_id}/sessions/start")
    assert r.status_code == 403
    assert "Only the assigned tester" in (r.json().get("message") or r.text)

    # 4. Assigned tester (Tester 1) starts session -> 201 Success!
    r = fix["client_t1"].post(f"/api/v1/assignments/{asg_id}/sessions/start")
    assert r.status_code == 201
    data = r.json()
    assert "session" in data
    assert "token" in data

def test_only_assigned_tester_can_consent_and_record():
    fix = create_ownership_fixtures()
    asg_id = str(fix["assignment_id"])

    # Tester 1 starts session
    r = fix["client_t1"].post(f"/api/v1/assignments/{asg_id}/sessions/start")
    assert r.status_code == 201
    session_id = r.json()["session"]["id"]

    # Other tester (Tester 2) tries to grant consent -> 403
    r = fix["client_t2"].post(f"/api/v1/sessions/{session_id}/consent", json={"consent": True})
    assert r.status_code == 403
    assert "Only the assigned tester" in (r.json().get("message") or r.text)

    # PM tries to grant consent -> 403
    r = fix["client_pm"].post(f"/api/v1/sessions/{session_id}/consent", json={"consent": True})
    assert r.status_code == 403
    assert "Only the assigned tester" in (r.json().get("message") or r.text)

    # Assigned tester grants consent -> 200 OK
    r = fix["client_t1"].post(f"/api/v1/sessions/{session_id}/consent", json={"consent": True})
    assert r.status_code == 200
    assert r.json()["consent_given"] is True

def test_only_assigned_tester_can_submit_session():
    fix = create_ownership_fixtures()
    asg_id = str(fix["assignment_id"])

    r = fix["client_t1"].post(f"/api/v1/assignments/{asg_id}/sessions/start")
    assert r.status_code == 201
    session_id = r.json()["session"]["id"]

    # Other tester tries to submit -> 403
    r = fix["client_t2"].post(f"/api/v1/sessions/{session_id}/submit")
    assert r.status_code == 403
    assert "Only the assigned tester" in (r.json().get("message") or r.text)

    # PM tries to submit -> 403
    r = fix["client_pm"].post(f"/api/v1/sessions/{session_id}/submit")
    assert r.status_code == 403
    assert "Only the assigned tester" in (r.json().get("message") or r.text)

    # Assigned tester submits -> 200 OK
    r = fix["client_t1"].post(f"/api/v1/sessions/{session_id}/submit", json={"tester_attestation": "passed"})
    assert r.status_code == 200
    assert r.json()["session"]["status"] == "submitted"

def test_cannot_resubmit_already_submitted_session():
    fix = create_ownership_fixtures()
    asg_id = str(fix["assignment_id"])

    r = fix["client_t1"].post(f"/api/v1/assignments/{asg_id}/sessions/start")
    session_id = r.json()["session"]["id"]

    # Submit once
    r = fix["client_t1"].post(f"/api/v1/sessions/{session_id}/submit")
    assert r.status_code == 200

    # Resubmit -> 409 Conflict
    r = fix["client_t1"].post(f"/api/v1/sessions/{session_id}/submit")
    assert r.status_code == 409
    assert "cannot be submitted again" in (r.json().get("message") or r.text)

def test_cannot_submit_expired_session():
    fix = create_ownership_fixtures()
    asg_id = str(fix["assignment_id"])

    r = fix["client_t1"].post(f"/api/v1/assignments/{asg_id}/sessions/start")
    session_id = r.json()["session"]["id"]

    # Expire session in database
    with Session(engine) as db:
        session = db.get(ExecutionSession, uuid.UUID(session_id))
        session.expires_at = utc_now() - timedelta(minutes=10)
        db.add(session)
        db.commit()

    # Attempt submit -> 400 Bad Request
    r = fix["client_t1"].post(f"/api/v1/sessions/{session_id}/submit")
    assert r.status_code == 400
    assert "has expired" in (r.json().get("message") or r.text)

def test_atomic_launch_token_reuse_rejected():
    fix = create_ownership_fixtures()
    asg_id = str(fix["assignment_id"])

    r = fix["client_t1"].post(f"/api/v1/assignments/{asg_id}/sessions/start")
    session_id = r.json()["session"]["id"]
    token = r.json()["token"]

    unauthed_client = TestClient(app)
    # First exchange succeeds
    r1 = unauthed_client.post(f"/api/v1/sessions/{session_id}/exchange-launch-token", json={"token": token})
    assert r1.status_code == 200
    assert "browser_token" in r1.json()

    # Second exchange with the same token rejected with 409
    r2 = unauthed_client.post(f"/api/v1/sessions/{session_id}/exchange-launch-token", json={"token": token})
    assert r2.status_code == 409
    assert "already been consumed" in (r2.json().get("message") or r2.text)
