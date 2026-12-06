import hmac
import hashlib
import json
import time
import uuid
from datetime import datetime, UTC
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.main import app
from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.evidence.models import ExecutionSession, EvidenceEvent
from app.modules.evidence.signing import compute_backend_signature


@pytest.fixture
def client():
    return TestClient(app)


def test_generic_customer_staging_integration(client):
    """
    Test generic customer application integration (e.g., PayPortal / Billing SaaS),
    verifying webhook deployment ingestion, signed backend outcome ingestion,
    and rule evaluation completely independent of ShopFlow.
    """
    admin_email = f"lead_{uuid.uuid4().hex[:6]}@payportal.internal"
    signing_secret = "sec_test_backend_signing_key_48chars_secure!!"
    webhook_secret = "sec_test_webhook_delivery_key_48chars_secure!"

    # 1. Register organization & project
    client.post("/api/v1/auth/signup", json={
        "email": admin_email,
        "password": "Password123!@#",
        "full_name": "PayPortal Platform Lead",
        "organization_name": "PayPortal Corp"
    })
    csrf = client.cookies.get("acceptiq_csrf")

    with Session(engine) as session:
        user = session.exec(select(User).where(User.email == admin_email)).first()
        mem = session.exec(select(Membership).where(Membership.user_id == user.id)).first()
        org_id = mem.organization_id

    p_resp = client.post(
        f"/api/v1/organizations/{org_id}/projects",
        json={
            "name": "PayPortal Checkout API",
            "key": f"PP{uuid.uuid4().hex[:4].upper()}",
            "description": "High-throughput payment gateway staging",
            "staging_origin": "https://staging.payportal.internal",
            "backend_signing_secret": signing_secret,
            "webhook_secret": webhook_secret,
        },
        headers={"X-CSRF-Token": csrf}
    )
    assert p_resp.status_code == 201
    project_id = uuid.UUID(p_resp.json()["id"])
    project_key = p_resp.json()["key"]
    role_response = client.put(f'/api/v1/projects/{project_id}/roles',
        json={'user_id': str(user.id), 'roles': ['pm','ba','tester']}, headers={'X-CSRF-Token': csrf})
    assert role_response.status_code == 200, role_response.text

    # 2. Ingest CI/CD deployment webhook with HMAC-SHA256 signature
    deployment_payload = {
        "event_id": f"deploy-evt-{uuid.uuid4().hex[:8]}",
        "project_key": project_key,
        "build_id": "build-pp-v2.1.0-rc3",
        "commit_sha": "a1b2c3d4e5f67890123456789abcdef012345678",
        "environment": "staging",
        "source": "gitlab-ci"
    }
    raw_deploy_body = json.dumps(deployment_payload).encode("utf-8")
    deploy_sig = "sha256=" + hmac.new(webhook_secret.encode("utf-8"), raw_deploy_body, hashlib.sha256).hexdigest()

    deploy_resp = client.post(
        "/api/v1/integrations/deployments",
        content=raw_deploy_body,
        headers={"Content-Type": "application/json", "X-Signature": deploy_sig}
    )
    assert deploy_resp.status_code == 200, deploy_resp.text
    release_cycle = deploy_resp.json()
    assert release_cycle["build_id"] == "build-pp-v2.1.0-rc3"
    assert release_cycle["commit_sha"] == "a1b2c3d4e5f67890123456789abcdef012345678"
    cycle_id = uuid.UUID(release_cycle["id"])

    # 3. Create checklist version & checklist item with verification rule
    with Session(engine) as session:
        cl_ver = ChecklistVersion(
            release_id=cycle_id,
            version_number=1,
            is_published=True
        )
        session.add(cl_ver)
        session.flush()

        item = ChecklistItem(
            checklist_version_id=cl_ver.id,
            criterion_key="PAY-01",
            title="Verify 3DS payment authorization outcome",
            purpose="Validate gateway authorization handling",
            preconditions="Customer authenticated in test checkout",
            steps=["Navigate to staging checkout", "Submit credit card details", "Confirm 3DS challenge"],
            expected_outcome="3DS authorization accepted and payment recorded",
            is_mandatory=True,
            min_assurance_level="L4",
            verification_rule={
                "trusted_event": "payportal.payment_authorized",
                "predicate": "status == 'authorized' AND amount == 1500",
                "activated": True
            }
        )
        session.add(item)
        session.flush()

        # Assign tester (the platform lead for this test)
        assignment = Assignment(
            release_id=cycle_id,
            item_id=item.id,
            tester_id=user.id,
            is_required=True,
            status="not_started"
        )
        session.add(assignment)
        session.commit()
        item_id = item.id
        assignment_id = assignment.id

    # 4. Start execution session
    start_resp = client.post(
        f"/api/v1/assignments/{assignment_id}/sessions/start",
        headers={"X-CSRF-Token": csrf}
    )
    assert start_resp.status_code == 201, start_resp.text
    session_id = uuid.UUID(start_resp.json()["session"]["id"])

    # 5. Consent to recording
    consent_resp = client.post(
        f"/api/v1/sessions/{session_id}/consent",
        json={"consent": True},
        headers={"X-CSRF-Token": csrf}
    )
    assert consent_resp.status_code == 200

    # 6. Record browser interactions
    events_batch = {
        "events": [
            {"event_type": "click", "payload": {"target": "button#pay-submit", "page": "/checkout"}},
            {"event_type": "input", "payload": {"target": "input#card-number", "masked": True}},
            {"event_type": "navigation", "payload": {"url": "https://staging.payportal.internal/confirmation"}}
        ]
    }
    client.post(
        f"/api/v1/sessions/{session_id}/browser-events",
        json=events_batch,
        headers={"X-CSRF-Token": csrf}
    )

    # 7. Generic staging backend emits signed outcome event
    now_ts = int(time.time())
    outcome_payload = {
        "session_id": str(session_id),
        "event_id": f"pay-evt-{uuid.uuid4().hex[:8]}",
        "event_type": "payportal.payment_authorized",
        "build_id": "build-pp-v2.1.0-rc3",
        "operation_id": "op_pay_998877",
        "attributes": {"amount": 1500, "currency": "AUD", "status": "authorized"}
    }
    raw_outcome = json.dumps(outcome_payload).encode("utf-8")
    sig = compute_backend_signature(raw_outcome, signing_secret, now_ts)
    outcome_sig_header = f"t={now_ts},v1={sig}"

    ingest_resp = client.post(
        "/api/v1/integrations/evidence/outcome",
        content=raw_outcome,
        headers={"Content-Type": "application/json", "X-Backend-Signature": outcome_sig_header}
    )
    assert ingest_resp.status_code == 200, ingest_resp.text
    assert ingest_resp.json()["status"] == "accepted"

    # 8. Submit session and evaluate
    submit_resp = client.post(
        f"/api/v1/sessions/{session_id}/submit",
        json={"tester_attestation": "passed", "tester_notes": "3DS transaction completed successfully"},
        headers={"X-CSRF-Token": csrf}
    )
    assert submit_resp.status_code == 200, submit_resp.text
    eval_result = submit_resp.json()
    assert eval_result["verification_status"] == "verified"
    assert eval_result["achieved_assurance_level"] == "L4"
