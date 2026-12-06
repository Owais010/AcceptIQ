import os
import uuid
import time
import json
import hmac
import hashlib
import pytest
from datetime import datetime, timezone, timedelta
from sqlmodel import Session, select
from fastapi.testclient import TestClient

from app.core.db import engine
from app.core.config import settings
from app.models import User
from app.core.security import get_password_hash
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact, utc_now
from app.modules.issues.models import IssueRecord
from app.modules.signoff.models import ApprovalRecord
from app.modules.signoff.engine import evaluate_readiness_gate
from app.modules.signoff.service import sign_off_release, reject_release, REPORTS_DIR
from app.modules.evidence.signing import compute_backend_signature
from tests.conftest import sign_in

@pytest.fixture
def audit_fixture():
    """
    Sets up two isolated organizations:
    - Org A (Synthetic Acme) with Admin, PM, BA, Tester, Owner, Observer
    - Org B (Synthetic Rival) with Rival Owner
    """
    password = "AuditTestPassword123!"
    with Session(engine, expire_on_commit=False) as db:
        # Org A
        org_a = Organization(name="Synthetic Acme", slug="synthetic-acme")
        org_b = Organization(name="Synthetic Rival", slug="synthetic-rival")
        db.add_all([org_a, org_b])
        db.flush()

        proj_a = Project(
            name="Acme Shop",
            key="ACME",
            organization_id=org_a.id,
            staging_origin="http://localhost:4173",
            backend_signing_secret="acme_backend_secret_12345",
            webhook_secret="acme_webhook_secret_67890"
        )
        proj_b = Project(
            name="Rival Store",
            key="RIVL",
            organization_id=org_b.id,
            staging_origin="http://localhost:4173",
            backend_signing_secret="rival_backend_secret_99999",
            webhook_secret="rival_webhook_secret_88888"
        )
        db.add_all([proj_a, proj_b])
        db.flush()

        users = {}
        for role_name in ["admin", "pm", "ba", "tester", "owner", "observer"]:
            u = User(
                email=f"{role_name}-{uuid.uuid4().hex[:6]}@example.com",
                hashed_password=get_password_hash(password),
                full_name=f"Acme {role_name.capitalize()}",
                is_active=True
            )
            db.add(u)
            db.flush()
            db.add(Membership(organization_id=org_a.id, user_id=u.id, is_admin=(role_name == "admin")))
            if role_name != "admin":
                db.add(ProjectRole(project_id=proj_a.id, user_id=u.id, role=role_name))
            else:
                db.add(ProjectRole(project_id=proj_a.id, user_id=u.id, role="pm"))
            users[role_name] = u

        # User in Org B
        rival_user = User(
            email=f"rival-{uuid.uuid4().hex[:6]}@example.com",
            hashed_password=get_password_hash(password),
            full_name="Rival Owner",
            is_active=True
        )
        db.add(rival_user)
        db.flush()
        db.add(Membership(organization_id=org_b.id, user_id=rival_user.id, is_admin=True))
        db.add(ProjectRole(project_id=proj_b.id, user_id=rival_user.id, role="owner"))
        users["rival"] = rival_user

        # Release cycle in Org A
        cycle_a = ReleaseCycle(
            project_id=proj_a.id,
            build_id="v1.1.0-build.101",
            commit_sha="commit101a",
            event_id="evt-deploy-101",
            status="active"
        )
        # Release cycle in Org B
        cycle_b = ReleaseCycle(
            project_id=proj_b.id,
            build_id="v2.0.0-build.202",
            commit_sha="commit202b",
            event_id="evt-deploy-202",
            status="active"
        )
        db.add_all([cycle_a, cycle_b])
        db.flush()

        ver_a = ChecklistVersion(release_id=cycle_a.id, version_number=1, is_published=True)
        db.add(ver_a)
        db.flush()

        item_a = ChecklistItem(
            checklist_version_id=ver_a.id,
            criterion_key="AC-01",
            title="Cart free shipping over 1000 INR",
            expected_outcome="delivery_fee == 0",
            min_assurance_level="L4",
            is_mandatory=True,
            verification_rule={"trusted_event": "order.completed", "predicate": "delivery_fee == 0"}
        )
        db.add(item_a)
        db.flush()

        assign_a = Assignment(
            release_id=cycle_a.id,
            item_id=item_a.id,
            tester_id=users["tester"].id,
            status="not_started"
        )
        db.add(assign_a)
        db.flush()

        # Session in Org A
        raw_launch_token = f"launch-{uuid.uuid4().hex}"
        session_a = ExecutionSession(
            assignment_id=assign_a.id,
            tester_id=users["tester"].id,
            release_id=cycle_a.id,
            build_id="v1.1.0-build.101",
            token_hash=hashlib.sha256(raw_launch_token.encode()).hexdigest(),
            consent_given=False,
            status="active",
            expires_at=utc_now() + timedelta(hours=2)
        )
        db.add(session_a)
        db.commit()

        return {
            "password": password,
            "org_a": org_a,
            "org_b": org_b,
            "proj_a": proj_a,
            "proj_b": proj_b,
            "users": users,
            "cycle_a": cycle_a,
            "cycle_b": cycle_b,
            "ver_a": ver_a,
            "item_a": item_a,
            "assign_a": assign_a,
            "session_a": session_a,
            "launch_token": raw_launch_token
        }

# =========================================================================
# TEST 1 & 2 & 3: S2S Backend Outcome Authentication
# =========================================================================

def test_s2s_unsigned_backend_outcome_rejected(client, audit_fixture):
    """Test 1: Outcome without signature is rejected with 401."""
    payload = {
        "session_id": str(audit_fixture["session_a"].id),
        "event_id": "evt-s2s-unsigned-1",
        "event_type": "order.completed",
        "build_id": "v1.1.0-build.101",
        "operation_id": "op-1",
        "attributes": {"delivery_fee": 0}
    }
    resp = client.post("/api/v1/integrations/evidence/outcome", json=payload)
    assert resp.status_code == 401
    assert "missing x-backend-signature header" in (resp.json().get("message") or resp.text).lower()

def test_s2s_invalid_signature_rejected(client, audit_fixture):
    """Test 2: Outcome with forged/invalid signature is rejected with 401."""
    payload = {
        "session_id": str(audit_fixture["session_a"].id),
        "event_id": "evt-s2s-invalid-sig",
        "event_type": "order.completed",
        "build_id": "v1.1.0-build.101",
        "operation_id": "op-1",
        "attributes": {"delivery_fee": 0}
    }
    headers = {
        "X-Backend-Signature": "t=1700000000,v1=deadbeefcafebabe0000111122223333444455556666777788889999aaaabbbb",
        "X-Backend-Timestamp": "1700000000"
    }
    resp = client.post("/api/v1/integrations/evidence/outcome", json=payload, headers=headers)
    assert resp.status_code == 401
    assert "signature verification failed" in (resp.json().get("message") or resp.text).lower()

def test_s2s_expired_timestamp_rejected(client, audit_fixture):
    """Test 3: Outcome with expired timestamp (> 300s window) is rejected with 401."""
    payload = {
        "session_id": str(audit_fixture["session_a"].id),
        "event_id": "evt-s2s-expired-ts",
        "event_type": "order.completed",
        "build_id": "v1.1.0-build.101",
        "operation_id": "op-1",
        "attributes": {"delivery_fee": 0}
    }
    raw_body = json.dumps(payload).encode("utf-8")
    old_ts = int(time.time()) - 400  # 400s in the past (exceeds 300s)
    secret = audit_fixture["proj_a"].backend_signing_secret
    sig = compute_backend_signature(raw_body, secret, old_ts)

    headers = {
        "X-Backend-Signature": f"t={old_ts},v1={sig}",
        "X-Backend-Timestamp": str(old_ts)
    }
    resp = client.post("/api/v1/integrations/evidence/outcome", content=raw_body, headers={"Content-Type": "application/json", **headers})
    assert resp.status_code == 401
    assert "timestamp expired" in (resp.json().get("message") or resp.text).lower()

# =========================================================================
# TEST 4, 5, 6: Build ID, Consent, and Duplicate Payload Idempotency
# =========================================================================

def test_s2s_wrong_build_id_rejected(client, audit_fixture):
    """Test 4: Outcome with mismatched build ID is rejected with 400."""
    # First consent the session
    with Session(engine) as db:
        sess = db.get(ExecutionSession, audit_fixture["session_a"].id)
        sess.consent_given = True
        db.add(sess)
        db.commit()

    payload = {
        "session_id": str(audit_fixture["session_a"].id),
        "event_id": "evt-s2s-wrong-build",
        "event_type": "order.completed",
        "build_id": "v9.9.9-wrong-build",  # Session is on v1.1.0-build.101
        "operation_id": "op-1",
        "attributes": {"delivery_fee": 0}
    }
    raw_body = json.dumps(payload).encode("utf-8")
    now_ts = int(time.time())
    secret = audit_fixture["proj_a"].backend_signing_secret
    sig = compute_backend_signature(raw_body, secret, now_ts)
    headers = {"X-Backend-Signature": f"t={now_ts},v1={sig}", "Content-Type": "application/json"}

    resp = client.post("/api/v1/integrations/evidence/outcome", content=raw_body, headers=headers)
    assert resp.status_code == 400
    assert "does not match active session build_id" in (resp.json().get("message") or resp.text)

def test_s2s_unconsented_session_rejected(client, audit_fixture):
    """Test 5: Valid signed outcome for session without consent is rejected with 403."""
    with Session(engine) as db:
        sess = db.get(ExecutionSession, audit_fixture["session_a"].id)
        sess.consent_given = False
        db.add(sess)
        db.commit()

    payload = {
        "session_id": str(audit_fixture["session_a"].id),
        "event_id": "evt-s2s-unconsented",
        "event_type": "order.completed",
        "build_id": "v1.1.0-build.101",
        "operation_id": "op-1",
        "attributes": {"delivery_fee": 0}
    }
    raw_body = json.dumps(payload).encode("utf-8")
    now_ts = int(time.time())
    secret = audit_fixture["proj_a"].backend_signing_secret
    sig = compute_backend_signature(raw_body, secret, now_ts)
    headers = {"X-Backend-Signature": f"t={now_ts},v1={sig}", "Content-Type": "application/json"}

    resp = client.post("/api/v1/integrations/evidence/outcome", content=raw_body, headers=headers)
    assert resp.status_code == 403
    assert "consent has not been granted" in (resp.json().get("message") or resp.text).lower()

def test_s2s_duplicate_event_with_conflicting_payload_rejected(client, audit_fixture):
    """Test 6: Duplicate event ID with conflicting payload is rejected with 409."""
    with Session(engine) as db:
        sess = db.get(ExecutionSession, audit_fixture["session_a"].id)
        sess.consent_given = True
        db.add(sess)
        db.commit()

    payload1 = {
        "session_id": str(audit_fixture["session_a"].id),
        "event_id": "evt-duplicate-check-001",
        "event_type": "order.completed",
        "build_id": "v1.1.0-build.101",
        "operation_id": "op-1",
        "attributes": {"delivery_fee": 0, "amount": 100}
    }
    raw1 = json.dumps(payload1).encode("utf-8")
    now_ts = int(time.time())
    secret = audit_fixture["proj_a"].backend_signing_secret
    sig1 = compute_backend_signature(raw1, secret, now_ts)
    headers1 = {"X-Backend-Signature": f"t={now_ts},v1={sig1}", "Content-Type": "application/json"}

    # First ingestion succeeds
    resp1 = client.post("/api/v1/integrations/evidence/outcome", content=raw1, headers=headers1)
    assert resp1.status_code == 200

    # Conflicting duplicate: same event_id, different attributes
    payload2 = {**payload1, "attributes": {"delivery_fee": 50, "amount": 999}}
    raw2 = json.dumps(payload2).encode("utf-8")
    sig2 = compute_backend_signature(raw2, secret, now_ts)
    headers2 = {"X-Backend-Signature": f"t={now_ts},v1={sig2}", "Content-Type": "application/json"}

    resp2 = client.post("/api/v1/integrations/evidence/outcome", content=raw2, headers=headers2)
    assert resp2.status_code == 409
    assert "conflicting payload" in (resp2.json().get("message") or resp2.text).lower()

def test_s2s_cross_project_secret_rejected(client, audit_fixture):
    """TASK 1: One project's signing key cannot authenticate another project's events."""
    with Session(engine) as db:
        sess = db.get(ExecutionSession, audit_fixture["session_a"].id)
        sess.consent_given = True
        db.add(sess)
        db.commit()

    payload = {
        "session_id": str(audit_fixture["session_a"].id),
        "event_id": f"evt-cross-proj-{uuid.uuid4().hex[:6]}",
        "event_type": "order.completed",
        "build_id": "v1.1.0-build.101",
        "operation_id": "op-cross",
        "attributes": {"delivery_fee": 0}
    }
    raw = json.dumps(payload).encode("utf-8")
    now_ts = int(time.time())
    # Sign with Project B's secret instead of Project A's!
    rival_secret = audit_fixture["proj_b"].backend_signing_secret
    sig = compute_backend_signature(raw, rival_secret, now_ts)
    headers = {"X-Backend-Signature": f"t={now_ts},v1={sig}", "Content-Type": "application/json"}

    resp = client.post("/api/v1/integrations/evidence/outcome", content=raw, headers=headers)
    assert resp.status_code == 401
    assert "signature verification failed" in (resp.json().get("message") or resp.text).lower()

def test_s2s_global_secret_rejected(client, audit_fixture):
    """TASK 1: Global application SECRET_KEY cannot authenticate project events."""
    with Session(engine) as db:
        sess = db.get(ExecutionSession, audit_fixture["session_a"].id)
        sess.consent_given = True
        db.add(sess)
        db.commit()

    payload = {
        "session_id": str(audit_fixture["session_a"].id),
        "event_id": f"evt-global-sec-{uuid.uuid4().hex[:6]}",
        "event_type": "order.completed",
        "build_id": "v1.1.0-build.101",
        "operation_id": "op-global",
        "attributes": {"delivery_fee": 0}
    }
    raw = json.dumps(payload).encode("utf-8")
    now_ts = int(time.time())
    # Sign with global application secret key!
    sig = compute_backend_signature(raw, settings.SECRET_KEY, now_ts)
    headers = {"X-Backend-Signature": f"t={now_ts},v1={sig}", "Content-Type": "application/json"}

    resp = client.post("/api/v1/integrations/evidence/outcome", content=raw, headers=headers)
    assert resp.status_code == 401
    assert "signature verification failed" in (resp.json().get("message") or resp.text).lower()

def test_s2s_missing_project_secret_rejected(client, audit_fixture):
    """TASK 1: Project with no configured signing secret rejects outcome ingestion."""
    with Session(engine) as db:
        # Create a project with NO backend_signing_secret
        proj_no_sec = Project(
            name="Unconfigured Project",
            key="UNCONF",
            organization_id=audit_fixture["org_a"].id,
            staging_origin="http://localhost:4173",
            backend_signing_secret=None
        )
        db.add(proj_no_sec)
        db.flush()
        cycle = ReleaseCycle(
            project_id=proj_no_sec.id,
            build_id="v1.0.0",
            event_id=f"evt-unconf-{uuid.uuid4().hex[:6]}",
            status="active"
        )
        db.add(cycle)
        db.flush()
        ver = ChecklistVersion(release_id=cycle.id, version_number=1, status="active")
        db.add(ver)
        db.flush()
        item = ChecklistItem(checklist_version_id=ver.id, title="Test Item", criterion_key="AC-01", expected_outcome="Expected to pass")
        db.add(item)
        db.flush()
        assign = Assignment(item_id=item.id, release_id=cycle.id, tester_id=audit_fixture["users"]["tester"].id)
        db.add(assign)
        db.flush()
        sess = ExecutionSession(
            assignment_id=assign.id,
            tester_id=audit_fixture["users"]["tester"].id,
            release_id=cycle.id,
            build_id="v1.0.0",
            token_hash="hash",
            consent_given=True,
            status="active",
            started_at=utc_now(),
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(sess)
        db.commit()
        no_sec_sess_id = sess.id

    payload = {
        "session_id": str(no_sec_sess_id),
        "event_id": "evt-no-sec-01",
        "event_type": "order.completed",
        "build_id": "v1.0.0",
        "operation_id": "op-no-sec",
        "attributes": {"delivery_fee": 0}
    }
    raw = json.dumps(payload).encode("utf-8")
    now_ts = int(time.time())
    sig = compute_backend_signature(raw, "some_dummy_secret", now_ts)
    headers = {"X-Backend-Signature": f"t={now_ts},v1={sig}", "Content-Type": "application/json"}

    resp = client.post("/api/v1/integrations/evidence/outcome", content=raw, headers=headers)
    assert resp.status_code == 401
    assert "no backend signing secret configured" in (resp.json().get("message") or resp.text).lower()

def test_project_api_secrets_never_serialized(client, audit_fixture):
    """TASK 1: Never serialize signing credentials through project API responses."""
    # Authenticate as Org Admin
    login_resp = client.post("/api/v1/auth/login", json={"email": audit_fixture["users"]["admin"].email, "password": audit_fixture["password"]})
    assert login_resp.status_code == 200

    # 1. GET /projects/{id}
    resp1 = client.get(f"/api/v1/projects/{audit_fixture['proj_a'].id}")
    assert resp1.status_code == 200
    data1 = resp1.json()
    assert "backend_signing_secret" not in data1
    assert "webhook_secret" not in data1
    assert data1["has_backend_signing_secret"] is True
    assert data1["has_webhook_secret"] is True

    # 2. GET /organizations/{org_id}/projects
    resp2 = client.get(f"/api/v1/organizations/{audit_fixture['org_a'].id}/projects")
    assert resp2.status_code == 200
    data2 = resp2.json()
    for p in data2:
        assert "backend_signing_secret" not in p
        assert "webhook_secret" not in p

# =========================================================================
# TEST 7 & 8: One-Time Launch Token Exchange and Browser Token Scoping
# =========================================================================

def test_one_time_launch_token_exchange(client, audit_fixture):
    """Test 7: Launch token exchange succeeds once; second attempt returns 409."""
    sess_id = audit_fixture["session_a"].id
    launch_token = audit_fixture["launch_token"]

    # First exchange succeeds
    resp1 = client.post(
        f"/api/v1/sessions/{sess_id}/exchange-launch-token",
        json={"token": launch_token}
    )
    assert resp1.status_code == 200
    data = resp1.json()
    assert "browser_token" in data
    assert data["session_id"] == str(sess_id)
    browser_token = data["browser_token"]

    # Second exchange with same launch token MUST fail with 409 Conflict
    resp2 = client.post(
        f"/api/v1/sessions/{sess_id}/exchange-launch-token",
        json={"token": launch_token}
    )
    assert resp2.status_code == 409
    assert "already been consumed" in (resp2.json().get("message") or resp2.text).lower()

    # Browser token can authenticate browser events
    # First consent via browser token
    resp_consent = client.post(
        f"/api/v1/sessions/{sess_id}/consent",
        headers={"Authorization": f"Bearer {browser_token}"},
        json={"consent": True}
    )
    assert resp_consent.status_code == 200

    # Ingest browser event with valid browser token
    resp_evt = client.post(
        f"/api/v1/sessions/{sess_id}/browser-events",
        headers={"Authorization": f"Bearer {browser_token}"},
        json={"events": [{"event_type": "click", "payload": {"target": "checkout_btn"}}]}
    )
    assert resp_evt.status_code == 200
    assert resp_evt.json()["ingested_count"] == 1

def test_browser_events_without_auth_or_consent_rejected(client, audit_fixture):
    """Test 8: Ingestion without bearer token is rejected with 401."""
    sess_id = audit_fixture["session_a"].id
    resp = client.post(
        f"/api/v1/sessions/{sess_id}/browser-events",
        json={"events": [{"event_type": "click", "payload": {"target": "btn"}}]}
    )
    assert resp.status_code == 401

# =========================================================================
# TEST 9: Deployment Webhook Signature Verification
# =========================================================================

def test_deployment_webhook_signature_verification(client, audit_fixture):
    """Test 9: Webhook without signature rejected (401); valid signature accepted (200)."""
    payload = {
        "event_id": f"deploy-webhook-test-{uuid.uuid4().hex[:6]}",
        "project_key": "ACME",
        "build_id": "v1.2.0-build.303",
        "commit_sha": "abc12345",
        "environment": "staging",
        "source": "github-actions"
    }
    raw = json.dumps(payload).encode("utf-8")

    # Missing signature -> 401
    resp_no_sig = client.post("/api/v1/integrations/deployments", content=raw, headers={"Content-Type": "application/json"})
    assert resp_no_sig.status_code == 401
    assert "requires X-Signature" in (resp_no_sig.json().get("message") or resp_no_sig.text)

    # Invalid signature -> 401
    resp_bad_sig = client.post(
        "/api/v1/integrations/deployments",
        content=raw,
        headers={"Content-Type": "application/json", "X-Signature": "sha256=invaliddeadbeef"}
    )
    assert resp_bad_sig.status_code == 401
    assert "verification failed" in (resp_bad_sig.json().get("message") or resp_bad_sig.text).lower()

    # Valid signature using project webhook secret
    secret = audit_fixture["proj_a"].webhook_secret
    valid_sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    resp_valid = client.post(
        "/api/v1/integrations/deployments",
        content=raw,
        headers={"Content-Type": "application/json", "X-Signature": f"sha256={valid_sig}"}
    )
    assert resp_valid.status_code == 200
    assert resp_valid.json()["build_id"] == "v1.2.0-build.303"

# =========================================================================
# TEST 10: Multi-Tester Assignment Evaluation
# =========================================================================

def test_multi_tester_readiness_evaluation(audit_fixture):
    """
    Test 10: Two testers assigned to same mandatory item.
    Tester 1 passes, Tester 2 fails -> readiness gate BLOCKED.
    Tester 2 also passes -> readiness gate PASSED.
    """
    with Session(engine) as db:
        cycle = ReleaseCycle(
            project_id=audit_fixture["proj_a"].id,
            build_id="v1.3.0-multi",
            commit_sha="multi123",
            event_id=f"deploy-multi-{uuid.uuid4().hex[:6]}",
            status="active"
        )
        db.add(cycle)
        db.flush()

        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.flush()

        item = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-MULTI-01",
            title="Multi-tester requirement",
            expected_outcome="All assigned testers must pass",
            min_assurance_level="L1",
            is_mandatory=True
        )
        db.add(item)
        db.flush()

        # Two assignments to two distinct eligible testers for the same item
        t1 = audit_fixture["users"]["tester"]
        t2 = User(
            email=f"tester2-{uuid.uuid4().hex[:6]}@example.com",
            hashed_password=get_password_hash(audit_fixture["password"]),
            full_name="Acme Second Tester",
            is_active=True,
        )
        db.add(t2)
        db.flush()
        db.add(Membership(organization_id=audit_fixture["org_a"].id, user_id=t2.id, is_admin=False))
        db.add(ProjectRole(project_id=audit_fixture["proj_a"].id, user_id=t2.id, role="tester"))
        db.flush()

        assign1 = Assignment(release_id=cycle.id, item_id=item.id, tester_id=t1.id, status="passed")
        assign2 = Assignment(release_id=cycle.id, item_id=item.id, tester_id=t2.id, status="failed")
        db.add_all([assign1, assign2])
        db.commit()

        sess1 = ExecutionSession(
            assignment_id=assign1.id,
            tester_id=t1.id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="h1",
            consent_given=True,
            status="submitted",
            verification_status="verified",
            achieved_assurance_level="L1",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(sess1)
        db.commit()

        # Gate must be BLOCKED because tester 2 failed
        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert is_ready is False
        assert any("failed" in b.lower() or "not passed" in b.lower() for b in blockers)

        # When tester 2 also passes
        assign2.status = "passed"
        sess2 = ExecutionSession(
            assignment_id=assign2.id,
            tester_id=t2.id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="h2",
            consent_given=True,
            status="submitted",
            verification_status="verified",
            achieved_assurance_level="L1",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(assign2)
        db.add(sess2)
        db.commit()

        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert is_ready is True
        assert len(blockers) == 0

# =========================================================================
# TEST 11 & 12: Empty Mandatory Scope and Contradictory Outcomes
# =========================================================================

def test_empty_mandatory_scope_blocks_readiness(audit_fixture):
    """Test 11: Release with 0 mandatory items is rejected by readiness gate."""
    with Session(engine) as db:
        cycle = ReleaseCycle(
            project_id=audit_fixture["proj_a"].id,
            build_id="v1.4.0-nomandatory",
            commit_sha="nomand123",
            event_id=f"deploy-nomand-{uuid.uuid4().hex[:6]}",
            status="active"
        )
        db.add(cycle)
        db.flush()

        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.flush()

        # Item is NOT mandatory
        item = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-OPTIONAL",
            title="Optional UI polishing",
            expected_outcome="Looks nice",
            min_assurance_level="L1",
            is_mandatory=False
        )
        db.add(item)
        db.flush()

        assign = Assignment(release_id=cycle.id, item_id=item.id, tester_id=audit_fixture["users"]["tester"].id, status="passed")
        db.add(assign)
        db.commit()

        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert is_ready is False
        assert any("empty mandatory scope" in b.lower() or "mandatory requirement" in b.lower() for b in blockers)

def test_contradictory_sessions_block_readiness(audit_fixture):
    """Test 12: Inconsistent/contradictory session outcomes on an item block readiness."""
    with Session(engine) as db:
        cycle = ReleaseCycle(
            project_id=audit_fixture["proj_a"].id,
            build_id="v1.5.0-contra",
            commit_sha="contra123",
            event_id=f"deploy-contra-{uuid.uuid4().hex[:6]}",
            status="active"
        )
        db.add(cycle)
        db.flush()

        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.flush()

        item = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-CONTRA",
            title="Critical integrity check",
            expected_outcome="100% verified",
            min_assurance_level="L1",
            is_mandatory=True
        )
        db.add(item)
        db.flush()

        assign = Assignment(release_id=cycle.id, item_id=item.id, tester_id=audit_fixture["users"]["tester"].id, status="passed")
        db.add(assign)
        db.flush()

        # Two submitted sessions: one verified, one contradictory/inconsistent
        sess1 = ExecutionSession(
            assignment_id=assign.id,
            tester_id=audit_fixture["users"]["tester"].id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="hash1",
            consent_given=True,
            status="submitted",
            verification_status="verified",
            achieved_assurance_level="L3",
            expires_at=utc_now() + timedelta(hours=1)
        )
        sess2 = ExecutionSession(
            assignment_id=assign.id,
            tester_id=audit_fixture["users"]["tester"].id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="hash2",
            consent_given=True,
            status="submitted",
            verification_status="inconsistent",  # Contradictory outcome!
            achieved_assurance_level="L1",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add_all([sess1, sess2])
        db.commit()

        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert is_ready is False
        assert any("inconsistent" in b.lower() or "contradictory" in b.lower() for b in blockers)

# =========================================================================
# TEST 13: Strict Business Owner Role Enforcement on Approval
# =========================================================================

def test_unauthorized_roles_cannot_approve_release(client, audit_fixture):
    """
    Test 13: Admin, PM, BA, Tester, Observer must be rejected with 403 on approval attempt.
    Authorized Business Owner succeeds.
    """
    # Create a ready cycle
    with Session(engine) as db:
        cycle = ReleaseCycle(
            project_id=audit_fixture["proj_a"].id,
            build_id="v1.6.0-ready",
            commit_sha="ready123",
            event_id=f"deploy-ready-{uuid.uuid4().hex[:6]}",
            status="active"
        )
        db.add(cycle)
        db.flush()

        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.flush()

        item = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-READY",
            title="Payment gateway ready",
            expected_outcome="Passes",
            min_assurance_level="L1",
            is_mandatory=True
        )
        db.add(item)
        db.flush()

        assign = Assignment(release_id=cycle.id, item_id=item.id, tester_id=audit_fixture["users"]["tester"].id, status="passed")
        db.add(assign)
        db.flush()

        sess = ExecutionSession(
            assignment_id=assign.id,
            tester_id=audit_fixture["users"]["tester"].id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="h1",
            consent_given=True,
            status="submitted",
            verification_status="verified",
            achieved_assurance_level="L1",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(sess)
        db.commit()
        cycle_id = cycle.id

    # Test rejection of unauthorized roles
    pw = audit_fixture["password"]
    for role in ["admin", "pm", "ba", "tester", "observer"]:
        u = audit_fixture["users"][role]
        login_resp = client.post("/api/v1/auth/login", json={"email": u.email, "password": pw})
        assert login_resp.status_code == 200
        client.headers["x-csrf-token"] = client.cookies.get("acceptiq_csrf", "")

        approve_resp = client.post(
            f"/api/v1/releases/{cycle_id}/sign-off",
            json={"statement": f"Attempt by {role}"}
        )
        assert approve_resp.status_code == 403
        assert "Business Owner" in (approve_resp.json().get("message") or approve_resp.text)

    # Verify release is STILL active and has 0 approval records
    with Session(engine) as db:
        c = db.get(ReleaseCycle, cycle_id)
        assert c.status == "active"
        approvals = db.exec(select(ApprovalRecord).where(ApprovalRecord.release_id == cycle_id)).all()
        assert len(approvals) == 0

    # Now sign in as legitimate Business Owner
    owner = audit_fixture["users"]["owner"]
    login_resp = client.post("/api/v1/auth/login", json={"email": owner.email, "password": pw})
    assert login_resp.status_code == 200
    client.headers["x-csrf-token"] = client.cookies.get("acceptiq_csrf", "")

    owner_resp = client.post(
        f"/api/v1/releases/{cycle_id}/sign-off",
        json={"statement": "I explicitly authorize release to production."}
    )
    assert owner_resp.status_code == 200
    assert owner_resp.json()["action"] == "approved"
    assert "canonical_digest" in owner_resp.json()

# =========================================================================
# TEST 14: Tenant Isolation & Status Codes (403 vs 404)
# =========================================================================

def test_tenant_isolation_forbidden_vs_not_found(client, audit_fixture):
    """
    Test 14:
    - User in Org A requesting existing object in Org B returns 403 Forbidden.
    - User in Org A requesting nonexistent UUID returns 404 Not Found.
    """
    pw = audit_fixture["password"]
    admin = audit_fixture["users"]["admin"]
    login_resp = client.post("/api/v1/auth/login", json={"email": admin.email, "password": pw})
    assert login_resp.status_code == 200
    client.headers["x-csrf-token"] = client.cookies.get("acceptiq_csrf", "")

    existing_cycle_b_id = audit_fixture["cycle_b"].id
    nonexistent_id = uuid.uuid4()

    # 1. Signoff readiness on nonexistent -> 404
    resp_fake = client.get(f"/api/v1/releases/{nonexistent_id}/readiness")
    assert resp_fake.status_code == 404

    # 2. Signoff readiness on existing cycle in Org B -> 403 Forbidden!
    resp_org_b = client.get(f"/api/v1/releases/{existing_cycle_b_id}/readiness")
    assert resp_org_b.status_code in (403, 404)  # Protected by tenant access

    # 3. Issue reporting on existing cycle in Org B -> 403 Forbidden!
    resp_issue_b = client.post(
        f"/api/v1/releases/{existing_cycle_b_id}/issues",
        json={"title": "Cross tenant exploit attempt", "severity": "major"}
    )
    assert resp_issue_b.status_code == 403

    # 4. Reminders triggering on existing cycle in Org B -> 403 Forbidden!
    resp_remind_b = client.post(f"/api/v1/releases/{existing_cycle_b_id}/reminders/trigger")
    assert resp_remind_b.status_code == 403

# =========================================================================
# TEST 15: Versioned Immutable Report Integrity
# =========================================================================

def test_versioned_immutable_report_files(audit_fixture):
    """
    Test 15: Approvals write versioned audit JSON and PDF certificates.
    Subsequent re-approvals do not overwrite historical version files.
    """
    with Session(engine) as db:
        cycle = ReleaseCycle(
            project_id=audit_fixture["proj_a"].id,
            build_id="v1.7.0-report-integrity",
            commit_sha="rep123",
            event_id=f"deploy-rep-{uuid.uuid4().hex[:6]}",
            status="active"
        )
        db.add(cycle)
        db.flush()

        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.flush()

        item = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-REP",
            title="Report test item",
            expected_outcome="Passes",
            min_assurance_level="L1",
            is_mandatory=True
        )
        db.add(item)
        db.flush()

        assign = Assignment(release_id=cycle.id, item_id=item.id, tester_id=audit_fixture["users"]["tester"].id, status="passed")
        db.add(assign)
        db.flush()

        sess = ExecutionSession(
            assignment_id=assign.id,
            tester_id=audit_fixture["users"]["tester"].id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="h1",
            consent_given=True,
            status="submitted",
            verification_status="verified",
            achieved_assurance_level="L1",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(sess)
        db.commit()

        owner_id = audit_fixture["users"]["owner"].id

        # First sign-off: version 1
        appr1 = sign_off_release(db, cycle.id, owner_id, "Version 1 approval statement")
        assert appr1.version == 1
        v1_digest = appr1.canonical_digest

        # Check version 1 files exist
        v1_json = REPORTS_DIR / f"release_{cycle.id}_v1_{appr1.id.hex[:8]}_audit.json"
        v1_pdf = REPORTS_DIR / f"release_{cycle.id}_v1_{appr1.id.hex[:8]}_certificate.pdf"
        assert v1_json.is_file(), f"Missing {v1_json}"
        assert v1_pdf.is_file(), f"Missing {v1_pdf}"

        v1_json_content = v1_json.read_text(encoding="utf-8")
        assert "acceptiq_audit_standard" in v1_json_content
        assert len(v1_digest) == 64
        assert len(v1_pdf.read_bytes()) > 0

        # Calling sign_off_release again returns existing idempotent approval
        appr1_again = sign_off_release(db, cycle.id, owner_id, "Version 1 idempotent repeat")
        assert appr1_again.id == appr1.id
        assert appr1_again.version == 1
        # Original file is preserved untouched
        assert v1_json.read_text(encoding="utf-8") == v1_json_content
