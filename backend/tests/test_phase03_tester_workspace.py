"""AcceptIQ Phase 3: Tester Workspace & 14 False-Pass Negative Scenarios."""
import io
import time
import json
import uuid
import hmac
import hashlib
import pytest
from PIL import Image
from sqlmodel import Session, select
from app.core.db import engine
from app.core.security import get_password_hash
from app.models import User
from app.modules.organizations.models import Project, ProjectRole, AuditEvent, Organization, Membership
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact
from app.modules.issues.models import IssueRecord
from tests.conftest import sign_in
from tests.test_phase02_requirements import requirement
from tests.test_phase02_rules import rule_case


def sign_backend_outcome(secret: str, payload_dict: dict, timestamp: int | None = None) -> tuple[bytes, dict]:
    now_ts = timestamp if timestamp is not None else int(time.time())
    raw_body = json.dumps(payload_dict, sort_keys=True).encode("utf-8")
    canonical = f"{now_ts}.{raw_body.decode('utf-8')}"
    sig = hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-Backend-Timestamp": str(now_ts),
        "X-Backend-Signature": f"t={now_ts},v1={sig}"
    }
    return raw_body, headers


def err_msg(res) -> str:
    try:
        data = res.json()
        if isinstance(data, dict):
            return str(data.get("message") or data.get("detail") or res.text)
    except Exception:
        pass
    return res.text


@pytest.fixture
def workspace_setup(client, identities, rule_case):
    """Sets up an assigned checklist item with an explicit L4 verification rule and project signing secret."""
    base, item = rule_case
    release_id = uuid.UUID(base.split('/')[-2])
    item_id = uuid.UUID(item['id'])
    project_id = uuid.UUID(identities['project'])
    tester_id = uuid.UUID(identities['tester']['id'])

    backend_secret = "test-backend-signing-secret-32-chars-ok"
    with Session(engine) as db:
        proj = db.get(Project, project_id)
        proj.backend_signing_secret = backend_secret
        db.add(proj)

        # Set L4 rule on the checklist item
        db_item = db.get(ChecklistItem, item_id)
        db_item.min_assurance_level = "L4"
        db_item.verification_rule = {
            "trusted_event": "order.checkout_calculated",
            "predicate": "delivery_fee_minor == 0 AND subtotal_minor > 100000",
            "instrumentation_confirmed": True
        }
        db.add(db_item)
        db.commit()

    # Assign tester to this item
    sign_in(client, identities, 'admin')
    res = client.post(f"/api/v1/releases/{release_id}/assignments", json={
        "item_id": str(item_id),
        "tester_id": str(tester_id),
        "is_required": True
    })
    assert res.status_code == 201, res.text
    assignment_id = res.json()["id"]

    return {
        "release_id": release_id,
        "item_id": item_id,
        "assignment_id": uuid.UUID(assignment_id),
        "project_id": project_id,
        "tester_id": tester_id,
        "backend_secret": backend_secret
    }


def test_neg01_uninstrumented_pass_rejected(client, identities, workspace_setup):
    """Scenario 1: Tester attempts to confirm pass without launching staging or verified evidence."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]

    # Direct pass attempt via status update
    res = client.put(f"/api/v1/assignments/{aid}/status", json={"status": "passed"})
    assert res.status_code == 400
    assert "without a verified submitted execution session" in err_msg(res)


def test_neg02_missing_recording_consent_rejected(client, identities, workspace_setup):
    """Scenario 2: Recording browser events before tester gives explicit consent."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]

    # Start session
    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    assert start_res.status_code == 201
    sid = start_res.json()["session"]["id"]
    token = start_res.json()["token"]

    # Staging exchanges launch token for browser token
    ex_res = client.post(f"/api/v1/sessions/{sid}/exchange-launch-token", json={"token": token})
    assert ex_res.status_code == 200
    b_token = ex_res.json()["browser_token"]

    # Staging browser client attempts to ingest events without consent
    client.headers["Authorization"] = f"Bearer {b_token}"
    evt_res = client.post(f"/api/v1/sessions/{sid}/browser-events", json={
        "events": [{"event_type": "click", "payload": {"action": "click", "target": "#checkout"}}]
    })
    assert evt_res.status_code == 403
    assert "consent has not been granted" in err_msg(evt_res)


def test_neg03_empty_rrweb_recording_rejected(client, identities, workspace_setup):
    """Scenario 3: Empty or invalid rrweb stream yields insufficient assurance, never passed."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]

    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]

    # Grant consent
    client.post(f"/api/v1/sessions/{sid}/consent", json={"consent": True})

    # Ingest empty rrweb events
    client.post(f"/api/v1/sessions/{sid}/rrweb-events", json={"events": []})

    # Submit session
    sub_res = client.post(f"/api/v1/sessions/{sid}/submit", json={"tester_attestation": "passed"})
    assert sub_res.status_code == 200
    assert sub_res.json()["verification_status"] == "insufficient"

    # Verify assignment was not marked passed
    with Session(engine) as db:
        assign = db.get(Assignment, aid)
        assert assign.status != "passed"


def test_neg04_unrelated_corrupt_screenshot_rejected(client, identities, workspace_setup):
    """Scenario 4: Corrupt or sub-100x100 screenshot artifact is rejected with HTTP 400."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]

    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]

    # Create sub-100x100 image (50x50)
    img = Image.new("RGB", (50, 50), color="red")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    res = client.post(
        f"/api/v1/sessions/{sid}/artifacts",
        files={"file": ("tiny.png", buf.getvalue(), "image/png")}
    )
    assert res.status_code == 400
    assert "below minimum requirements" in err_msg(res)


def test_neg05_insufficient_assurance_tier_rejected(client, identities, workspace_setup):
    """Scenario 5: Requirement demands L4, but only L3 browser events submitted."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]

    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]
    client.post(f"/api/v1/sessions/{sid}/consent", json={"consent": True})

    # Record valid rrweb events (L3 level)
    rrweb_events = [
        {"type": 0, "data": {}},
        {"type": 2, "data": {"node": {"tag": "html"}}},
        {"type": 3, "data": {"source": 1}}
    ]
    client.post(f"/api/v1/sessions/{sid}/rrweb-events", json={"events": rrweb_events})

    # Tester attempts pass submission without L4 backend event
    sub_res = client.post(f"/api/v1/sessions/{sid}/submit", json={"tester_attestation": "passed"})
    assert sub_res.status_code == 200
    assert sub_res.json()["verification_status"] == "insufficient"
    assert "Required L4 authenticated event" in sub_res.json()["reason"]

    with Session(engine) as db:
        assign = db.get(Assignment, aid)
        assert assign.status != "passed"


def test_neg06_invalid_backend_signature_rejected(client, identities, workspace_setup):
    """Scenario 6: Forged HMAC signature on outcome ingestion is rejected with HTTP 401."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]
    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]
    client.post(f"/api/v1/sessions/{sid}/consent", json={"consent": True})

    payload = {
        "session_id": sid,
        "event_id": f"evt-{uuid.uuid4().hex[:8]}",
        "event_type": "order.checkout_calculated",
        "build_id": "v1.0.0",
        "operation_id": "op-1",
        "attributes": {"delivery_fee_minor": 0, "subtotal_minor": 120000}
    }
    # Sign with WRONG secret
    raw_body, headers = sign_backend_outcome("wrong-fake-secret", payload)

    client.headers.update(headers)
    res = client.post("/api/v1/integrations/evidence/outcome", content=raw_body)
    assert res.status_code == 401
    assert "signature verification failed" in err_msg(res)


def test_neg07_outdated_build_id_rejected(client, identities, workspace_setup):
    """Scenario 7: Outcome event emitted with build_id mismatch against active session."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]
    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]
    client.post(f"/api/v1/sessions/{sid}/consent", json={"consent": True})

    payload = {
        "session_id": sid,
        "event_id": f"evt-{uuid.uuid4().hex[:8]}",
        "event_type": "order.checkout_calculated",
        "build_id": "v999.0.0",  # Mismatched build
        "operation_id": "op-1",
        "attributes": {"delivery_fee_minor": 0, "subtotal_minor": 120000}
    }
    raw_body, headers = sign_backend_outcome(workspace_setup["backend_secret"], payload)
    client.headers.update(headers)
    res = client.post("/api/v1/integrations/evidence/outcome", content=raw_body)
    assert res.status_code == 400
    assert "does not match active session build_id" in err_msg(res)


def test_neg08_cross_session_replay_rejected(client, identities, workspace_setup):
    """Scenario 8: Replaying duplicate event_id across different payload/sessions is rejected."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]
    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]
    client.post(f"/api/v1/sessions/{sid}/consent", json={"consent": True})

    with Session(engine) as db:
        cycle = db.get(ReleaseCycle, workspace_setup["release_id"])
        build_id = cycle.build_id

    event_id = f"evt-replay-{uuid.uuid4().hex[:8]}"
    payload = {
        "session_id": sid,
        "event_id": event_id,
        "event_type": "order.checkout_calculated",
        "build_id": build_id,
        "operation_id": "op-1",
        "attributes": {"delivery_fee_minor": 0, "subtotal_minor": 120000}
    }
    raw_body, headers = sign_backend_outcome(workspace_setup["backend_secret"], payload)
    client.headers.update(headers)
    res = client.post("/api/v1/integrations/evidence/outcome", content=raw_body)
    assert res.status_code == 200

    # Start a second session and attempt to replay the same event_id
    start2 = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid2 = start2.json()["session"]["id"]
    client.post(f"/api/v1/sessions/{sid2}/consent", json={"consent": True})

    payload2 = {
        "session_id": sid2,
        "event_id": event_id,  # Same event_id
        "event_type": "order.checkout_calculated",
        "build_id": build_id,
        "operation_id": "op-2",
        "attributes": {"delivery_fee_minor": 0, "subtotal_minor": 120000}
    }
    raw2, head2 = sign_backend_outcome(workspace_setup["backend_secret"], payload2)
    client.headers.update(head2)
    res2 = client.post("/api/v1/integrations/evidence/outcome", content=raw2)
    assert res2.status_code == 409
    assert "Duplicate event_id detected" in err_msg(res2)


def test_neg09_cross_tenant_pollution_rejected(client, identities, workspace_setup):
    """Scenario 9: Signing outcome using another tenant's secret is rejected."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]
    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]
    client.post(f"/api/v1/sessions/{sid}/consent", json={"consent": True})

    # Sign using other org's secret
    other_secret = "other-organization-secret-32-chars"
    payload = {
        "session_id": sid,
        "event_id": f"evt-{uuid.uuid4().hex[:8]}",
        "event_type": "order.checkout_calculated",
        "build_id": "v1.0.0",
        "operation_id": "op-1",
        "attributes": {"delivery_fee_minor": 0, "subtotal_minor": 120000}
    }
    raw_body, headers = sign_backend_outcome(other_secret, payload)
    client.headers.update(headers)
    res = client.post("/api/v1/integrations/evidence/outcome", content=raw_body)
    assert res.status_code == 401


def test_neg10_contradictory_outcome_rejected(client, identities, workspace_setup):
    """Scenario 10: Backend outcome attributes contradict rule predicate -> session inconsistent & assignment failed."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]
    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]
    client.post(f"/api/v1/sessions/{sid}/consent", json={"consent": True})

    with Session(engine) as db:
        cycle = db.get(ReleaseCycle, workspace_setup["release_id"])
        build_id = cycle.build_id

    # Emit CONTRADICTORY outcome: delivery_fee_minor = 8000 when subtotal > 100000
    payload = {
        "session_id": sid,
        "event_id": f"evt-{uuid.uuid4().hex[:8]}",
        "event_type": "order.checkout_calculated",
        "build_id": build_id,
        "operation_id": "op-bad",
        "attributes": {"delivery_fee_minor": 8000, "subtotal_minor": 120000}
    }
    raw_body, headers = sign_backend_outcome(workspace_setup["backend_secret"], payload)
    client.headers.update(headers)
    res = client.post("/api/v1/integrations/evidence/outcome", content=raw_body)
    assert res.status_code == 200

    # Tester claims 'passed'
    client.headers.pop("X-Backend-Signature", None)
    client.headers.pop("X-Backend-Timestamp", None)
    sub_res = client.post(f"/api/v1/sessions/{sid}/submit", json={"tester_attestation": "passed"})
    assert sub_res.status_code == 200
    assert sub_res.json()["verification_status"] == "inconsistent"
    assert "violated rule" in sub_res.json()["reason"]

    # Assignment must be transitioned to failed (NOT passed)
    with Session(engine) as db:
        assign = db.get(Assignment, aid)
        assert assign.status == "failed"


def test_neg11_revoked_tester_execution_rejected(client, identities, workspace_setup):
    """Scenario 11: Tester reassigned or revoked before submission cannot submit."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]
    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]

    # Admin unassigns or revokes tester
    sign_in(client, identities, 'admin')
    with Session(engine) as db:
        role = db.exec(select(ProjectRole).where(
            ProjectRole.project_id == workspace_setup["project_id"],
            ProjectRole.user_id == workspace_setup["tester_id"]
        )).first()
        if role:
            db.delete(role)
            db.commit()

    # Revoked tester attempts to submit
    sign_in(client, identities, 'tester')
    sub_res = client.post(f"/api/v1/sessions/{sid}/submit", json={"tester_attestation": "passed"})
    assert sub_res.status_code == 403


def test_neg12_unauthorized_api_caller_rejected(client, identities, workspace_setup):
    """Scenario 12: Unassigned observer or foreign user cannot start session on assignment."""
    sign_in(client, identities, 'observer')
    aid = workspace_setup["assignment_id"]

    res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    assert res.status_code == 403
    assert any(msg in err_msg(res) for msg in ("Only the assigned tester", "Required project role is missing"))


def test_neg13_closed_release_cycle_rejected(client, identities, workspace_setup):
    """Scenario 13: Cannot start sessions or submit evidence against an approved/closed release."""
    with Session(engine) as db:
        cycle = db.get(ReleaseCycle, workspace_setup["release_id"])
        cycle.status = "approved"
        db.add(cycle)
        db.commit()

    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]

    res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    assert res.status_code == 409
    assert any(msg in err_msg(res) for msg in ("Execution is unavailable on a closed release.", "Cannot start an execution session"))


def test_neg14_pm_admin_bypass_rejected(client, identities, workspace_setup):
    """Scenario 14: PM/Admin cannot bypass tester and mark an assignment passed."""
    sign_in(client, identities, 'admin')
    aid = workspace_setup["assignment_id"]

    res = client.put(f"/api/v1/assignments/{aid}/status", json={"status": "passed"})
    assert res.status_code == 403
    assert "cannot mark another tester's execution as passed" in err_msg(res)


def test_pos01_blocked_assignment_workflow(client, identities, workspace_setup):
    """Test dedicated blocker flow with category, notes, and audit trail."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]

    res = client.post(f"/api/v1/assignments/{aid}/block", json={
        "category": "environment_down",
        "description": "Staging port 4173 timed out during checkout simulation."
    })
    assert res.status_code == 200
    assert res.json()["status"] == "blocked"
    assert "[ENVIRONMENT_DOWN]" in res.json()["notes"]

    # Verify audit trail
    with Session(engine) as db:
        audit_ev = db.exec(select(AuditEvent).where(
            AuditEvent.action == "assignment_blocked",
            AuditEvent.object_id == str(aid)
        )).first()
        assert audit_ev is not None
        assert audit_ev.details.get("category") == "environment_down"


def test_pos02_report_failure_workflow(client, identities, workspace_setup):
    """Test dedicated report failure flow with defect creation and status transition."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]

    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]

    res = client.post(f"/api/v1/assignments/{aid}/report-failure", json={
        "session_id": sid,
        "title": "Delivery fee charged on order over 1000",
        "description": "Expected free delivery, but 8000 paise fee was applied.",
        "repro_steps": "1. Add item > 1000\n2. View cart\n3. Calculate delivery fee",
        "severity": "critical"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["assignment"]["status"] == "failed"
    assert data["issue"]["title"] == "Delivery fee charged on order over 1000"
    assert data["issue"]["severity"] == "critical"

    # Reporting a failure without evidence must not manufacture a verified contradiction.
    with Session(engine) as db:
        sess = db.get(ExecutionSession, uuid.UUID(sid))
        assert sess.status == "submitted"
        assert sess.verification_status == "no_evidence"
        assert sess.achieved_assurance_level == "none"

        # Verify defect in IssueRecord
        issue = db.exec(select(IssueRecord).where(IssueRecord.assignment_id == aid)).first()
        assert issue is not None
        assert issue.severity == "critical"


def test_pos03_workspace_endpoint(client, identities, workspace_setup):
    """Test GET /assignments/{id}/workspace returns complete contextual execution view."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]

    res = client.get(f"/api/v1/assignments/{aid}/workspace")
    assert res.status_code == 200
    data = res.json()
    assert data["assignment"]["id"] == str(aid)
    assert data["item"]["min_assurance_level"] == "L4"
    assert data["project"]["id"] == str(workspace_setup["project_id"])
    assert data["tester"]["id"] == str(workspace_setup["tester_id"])
    assert "sessions" in data
    assert "issues" in data


def test_pos04_evidence_inspector_and_tenant_isolation(client, identities, workspace_setup):
    """Test Evidence Inspector endpoint GET /sessions/{id} returns details and enforces tenant isolation."""
    sign_in(client, identities, 'tester')
    aid = workspace_setup["assignment_id"]
    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    sid = start_res.json()["session"]["id"]

    # Tester in tenant can access session detail
    res = client.get(f"/api/v1/sessions/{sid}")
    assert res.status_code == 200
    detail = res.json()
    assert detail["session"]["id"] == sid
    assert "events" in detail
    assert "artifacts" in detail

    # Create a user in a completely different foreign organization
    foreign_email = f"foreign-{uuid.uuid4().hex[:8]}@other.internal"
    with Session(engine) as db:
        foreign_user = User(
            email=foreign_email,
            hashed_password=get_password_hash("SecretPassword123!"),
            full_name="Foreign Tenant User"
        )
        db.add(foreign_user)
        db.flush()
        db.add(Membership(organization_id=uuid.UUID(identities["other_org"]), user_id=foreign_user.id, is_admin=False))
        db.commit()

    # Sign in as foreign tenant user
    client.post("/api/v1/auth/login", json={"email": foreign_email, "password": "SecretPassword123!"})
    client.headers["x-csrf-token"] = client.cookies.get("acceptiq_csrf")

    # Foreign tenant user accessing the session receives 403 Forbidden
    res_foreign = client.get(f"/api/v1/sessions/{sid}")
    assert res_foreign.status_code == 403


