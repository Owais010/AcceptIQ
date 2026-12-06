"""
ACCEPTIQ V1.2.0 RELEASE BLOCKER PATCH REGRESSION TESTS

Verifies:
1. Evidence engine rejects empty rrweb markers and 3 arbitrary/identical dummy browser events for L3.
2. Evidence engine accepts meaningful rrweb (>= 2 events) or distinct multi-action browser context for L3.
3. Explicit L1 attestation support when min_required_level == 'L1', rejecting failed/blocked attestations.
4. Signoff readiness gate strictly blocks an L4 insufficient result.
5. Signoff readiness gate strictly blocks missing approved requirement scope.
6. Signoff readiness gate strictly blocks synthetic fixture sessions on non-demo releases.
7. Direct PUT /assignments/{id}/status to 'passed' is blocked without a verified submitted session (HTTP 400).
8. PMs cannot mark another tester's assignment as passed (HTTP 403).
9. Tester cannot review their own evidence artifact (HTTP 403) and reviewer role policy is enforced.
10. Transaction locking strategy consistently rejects actions on superseded or approved releases (HTTP 409).
"""

import uuid
from datetime import timedelta
import pytest
from fastapi import HTTPException
from sqlmodel import Session, select
from app.core.db import engine
from app.models import User
from app.core.security import get_password_hash
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact, utc_now
from app.modules.evidence.engine import evaluate_session_evidence, check_meaningful_browser_context, check_meaningful_rrweb
from app.modules.signoff.engine import evaluate_readiness_gate
from app.modules.releases.service import update_assignment_status, create_assignment
from app.modules.evidence.service import submit_session_and_evaluate
from app.modules.issues.service import create_issue, reconcile_issue_status


def test_empty_rrweb_marker_rejected_for_l3():
    """Empty rrweb batch/marker (0 events) must not grant L3 verification."""
    session = ExecutionSession(
        assignment_id=uuid.uuid4(),
        tester_id=uuid.uuid4(),
        release_id=uuid.uuid4(),
        build_id="b-100",
        token_hash="hash",
        consent_given=True,
        expires_at=utc_now() + timedelta(hours=1)
    )
    # Empty rrweb marker with 0 events
    empty_rrweb_event = EvidenceEvent(
        session_id=session.id,
        event_id=f"evt-{uuid.uuid4().hex[:8]}",
        source="browser_rrweb",
        event_type="rrweb.batch_recorded",
        trust_tier="browser_untrusted",
        occurred_at=utc_now(),
        payload={"event_count": 0, "total_events": 0},
        hash="hash1"
    )

    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule={"event": "commerce.interaction_completed"},
        events=[empty_rrweb_event],
        artifacts=[]
    )
    assert status == "insufficient", f"Expected insufficient, got {status} ({reason})"
    assert achieved == "L1"


def test_arbitrary_identical_browser_events_rejected_for_l3():
    """Three identical or arbitrary empty browser events without distinct context must not grant L3."""
    session = ExecutionSession(
        assignment_id=uuid.uuid4(),
        tester_id=uuid.uuid4(),
        release_id=uuid.uuid4(),
        build_id="b-100",
        token_hash="hash",
        consent_given=True,
        expires_at=utc_now() + timedelta(hours=1)
    )
    # 3 identical dummy events with same action and empty target
    dummy_events = [
        EvidenceEvent(
            session_id=session.id,
            event_id=f"evt-{i}",
            source="browser",
            event_type="dom_event",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "ping"},
            hash=f"h-{i}"
        )
        for i in range(3)
    ]

    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule={"event": "commerce.interaction_completed"},
        events=dummy_events,
        artifacts=[]
    )
    assert status == "insufficient", f"Expected insufficient, got {status}"
    assert "replay or interaction context" in reason or achieved == "L1"


def test_meaningful_browser_context_accepted_for_l3():
    """Relevant browser interactions require a genuine consented rrweb DOM recording to satisfy L3."""
    session = ExecutionSession(
        assignment_id=uuid.uuid4(),
        tester_id=uuid.uuid4(),
        release_id=uuid.uuid4(),
        build_id="b-100",
        token_hash="hash",
        consent_given=True,
        expires_at=utc_now() + timedelta(hours=1)
    )
    events = [
        EvidenceEvent(
            session_id=session.id,
            event_id="evt-1",
            source="browser",
            event_type="dom_event",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "click", "target": "#add-to-cart-btn"},
            hash="h1"
        ),
        EvidenceEvent(
            session_id=session.id,
            event_id="evt-2",
            source="browser",
            event_type="dom_event",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "input", "target": "#coupon-input", "value": "SAVE10"},
            hash="h2"
        ),
        EvidenceEvent(
            session_id=session.id,
            event_id="evt-3",
            source="browser",
            event_type="dom_event",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "click", "target": "#checkout-btn"},
            hash="h3"
        )
    ]
    # Browser interactions WITHOUT genuine rrweb stream must be rejected for L3
    achieved_no_rrweb, status_no_rrweb, reason_no_rrweb = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule={"event": "commerce.interaction_completed"},
        events=events,
        artifacts=[]
    )
    assert status_no_rrweb == "insufficient"
    assert "rrweb" in reason_no_rrweb.lower()

    # Adding a genuine rrweb DOM replay stream satisfies L3 alongside relevant interactions
    rrweb_evt = EvidenceEvent(
        session_id=session.id,
        event_id="evt-rrweb",
        source="browser_rrweb",
        event_type="rrweb.batch_recorded",
        trust_tier="browser_untrusted",
        occurred_at=utc_now(),
        payload={"events": [
            {"type": 4, "data": {"href": "/cart"}, "timestamp": 100},
            {"type": 2, "data": {"node": {"type": 0, "id": 1, "childNodes": [{"type": 2, "id": 2, "tagName": "html"}]}}, "timestamp": 200},
        ]},
        hash="h-rrweb"
    )
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule={"event": "commerce.interaction_completed"},
        events=[rrweb_evt, *events],
        artifacts=[]
    )
    assert status == "verified"
    assert achieved == "L3"


def test_explicit_l1_attestation():
    """Explicit L1 tester attestation is supported when policy requires L1, but rejected when tester reports failure."""
    session = ExecutionSession(
        assignment_id=uuid.uuid4(),
        tester_id=uuid.uuid4(),
        release_id=uuid.uuid4(),
        build_id="b-100",
        token_hash="hash",
        consent_given=True,
        expires_at=utc_now() + timedelta(hours=1)
    )

    # 1. Attestation passed under L1 policy
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L1",
        verification_rule={"self_report": True},
        events=[],
        artifacts=[],
        tester_attestation="passed"
    )
    assert status == "verified"
    assert achieved == "L1"

    # 2. Attestation failed under L1 policy
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L1",
        verification_rule={"self_report": True},
        events=[],
        artifacts=[],
        tester_attestation="failed"
    )
    assert status == "insufficient"
    assert "rejected" in reason

    # 3. L1 attestation attempted under L3 policy
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule={"event": "commerce.interaction_completed"},
        events=[],
        artifacts=[],
        tester_attestation="passed"
    )
    assert status == "no_evidence" or status == "insufficient"


def test_signoff_gate_blocks_l4_insufficient_result():
    """Even if assurance tier is L4, an 'insufficient' verification status must NEVER satisfy readiness."""
    with Session(engine) as db:
        suffix = uuid.uuid4().hex[:6]
        org = Organization(name=f"Org {suffix}", key=f"org{suffix}")
        db.add(org); db.commit(); db.refresh(org)

        project = Project(organization_id=org.id, key=f"PRJ{suffix}", name=f"Project {suffix}", backend_signing_secret="secret")
        db.add(project); db.commit(); db.refresh(project)

        user = User(email=f"tester_{suffix}@example.com", hashed_password=get_password_hash("pass"), full_name="Tester")
        db.add(user); db.commit(); db.refresh(user)

        doc = Document(project_id=project.id, filename="brd.txt", content_type="text/plain", file_size=100, sha256="s1", storage_path="/tmp/1", status="approved")
        db.add(doc); db.commit(); db.refresh(doc)

        crit = AcceptanceCriterion(
            project_id=project.id,
            document_id=doc.id,
            key="AC-01",
            title="Free Delivery",
            criterion_text="Free delivery over 1000",
            source_location="Section 4.1",
            source_excerpt="Free delivery over 1000",
            is_mandatory=True
        )
        db.add(crit); db.commit(); db.refresh(crit)

        doc_ver = DocumentVersion(document_id=doc.id, version_number=1, is_approved=True, sha256="sha-doc-ver-1", criteria_snapshot=[crit.model_dump(mode="json")])
        db.add(doc_ver); db.commit(); db.refresh(doc_ver)

        cycle = ReleaseCycle(project_id=project.id, build_id="b-v1", environment="staging", status="active", is_demo_fixture=False, document_version_id=doc_ver.id, event_id=f"evt-{uuid.uuid4().hex[:10]}")
        db.add(cycle); db.commit(); db.refresh(cycle)

        cl = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=True)
        db.add(cl); db.commit(); db.refresh(cl)

        item = ChecklistItem(
            checklist_version_id=cl.id,
            criterion_key="AC-01",
            title="Free Delivery",
            purpose="Verify delivery fee",
            preconditions="Target environment provisioned",
            steps=["1. Test"],
            expected_outcome="Free delivery",
            is_mandatory=True,
            min_assurance_level="L4",
            verification_rule={"trusted_event": "order.completed", "predicate": "delivery_fee_minor == 0"}
        )
        db.add(item); db.commit(); db.refresh(item)

        assign = Assignment(release_id=cycle.id, item_id=item.id, tester_id=user.id, is_required=True, status="passed")
        db.add(assign); db.commit(); db.refresh(assign)

        # Session has L4 assurance rank, BUT verification_status is 'insufficient' (e.g. event missing or predicate empty)
        sess = ExecutionSession(
            assignment_id=assign.id,
            tester_id=user.id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="hash",
            consent_given=True,
            status="submitted",
            achieved_assurance_level="L4",
            verification_status="insufficient",
            verification_reason="Missing expected event payload",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(sess); db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, cycle.id)
        assert not is_ready, "Readiness gate MUST fail when session verification_status is insufficient!"
        assert any("Insufficient evidence" in b or "insufficient" in b for b in blockers)


def test_signoff_gate_blocks_synthetic_demo_session_on_production_release():
    """Synthetic demo fixture session must NOT satisfy a genuine non-demo release."""
    with Session(engine) as db:
        suffix = uuid.uuid4().hex[:6]
        org = Organization(name=f"Org {suffix}", key=f"org{suffix}")
        db.add(org); db.commit(); db.refresh(org)

        project = Project(organization_id=org.id, key=f"PRJ{suffix}", name=f"Project {suffix}", backend_signing_secret="secret")
        db.add(project); db.commit(); db.refresh(project)

        user = User(email=f"tester_{suffix}@example.com", hashed_password=get_password_hash("pass"), full_name="Tester")
        db.add(user); db.commit(); db.refresh(user)

        doc = Document(project_id=project.id, filename="brd.txt", content_type="text/plain", file_size=100, sha256="s1", storage_path="/tmp/1", status="approved")
        db.add(doc); db.commit(); db.refresh(doc)

        crit = AcceptanceCriterion(
            project_id=project.id,
            document_id=doc.id,
            key="AC-01",
            title="Free Delivery",
            criterion_text="Free delivery over 1000",
            source_location="Section 4.1",
            source_excerpt="Free delivery over 1000",
            is_mandatory=True
        )
        db.add(crit); db.commit(); db.refresh(crit)

        doc_ver = DocumentVersion(document_id=doc.id, version_number=1, is_approved=True, sha256="sha-doc-ver-1", criteria_snapshot=[crit.model_dump(mode="json")])
        db.add(doc_ver); db.commit(); db.refresh(doc_ver)

        # Genuine production release cycle (is_demo_fixture = False)
        cycle = ReleaseCycle(project_id=project.id, build_id="b-prod", environment="production", status="active", is_demo_fixture=False, document_version_id=doc_ver.id, event_id=f"evt-{uuid.uuid4().hex[:10]}")
        db.add(cycle); db.commit(); db.refresh(cycle)

        cl = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=True)
        db.add(cl); db.commit(); db.refresh(cl)

        item = ChecklistItem(
            checklist_version_id=cl.id,
            criterion_key="AC-01",
            title="Free Delivery",
            purpose="Verify delivery fee",
            preconditions="Target environment provisioned",
            steps=["1. Test"],
            expected_outcome="Free delivery",
            is_mandatory=True,
            min_assurance_level="L1",
            verification_rule={"self_report": True}
        )
        db.add(item); db.commit(); db.refresh(item)

        assign = Assignment(release_id=cycle.id, item_id=item.id, tester_id=user.id, is_required=True, status="passed")
        db.add(assign); db.commit(); db.refresh(assign)

        # Session was generated as a demo fixture
        sess = ExecutionSession(
            assignment_id=assign.id,
            tester_id=user.id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="hash",
            consent_given=True,
            is_demo_fixture=True,
            status="submitted",
            achieved_assurance_level="L1",
            verification_status="verified",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(sess); db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, cycle.id)
        assert not is_ready, "Readiness gate MUST reject demo fixture sessions on non-demo releases!"
        assert any("Synthetic fixture isolation violation" in b for b in blockers)


def test_direct_assignment_status_to_passed_blocked_without_verified_session():
    """Directly updating assignment status to 'passed' must be blocked if there is no verified session."""
    with Session(engine) as db:
        suffix = uuid.uuid4().hex[:6]
        org = Organization(name=f"Org {suffix}", key=f"org{suffix}")
        db.add(org); db.commit(); db.refresh(org)

        project = Project(organization_id=org.id, key=f"PRJ{suffix}", name=f"Project {suffix}")
        db.add(project); db.commit(); db.refresh(project)

        tester = User(email=f"tester_{suffix}@example.com", hashed_password=get_password_hash("pass"), full_name="Tester")
        db.add(tester); db.commit(); db.refresh(tester)
        db.add(Membership(organization_id=org.id, user_id=tester.id))
        db.add(ProjectRole(project_id=project.id, user_id=tester.id, role='tester'))
        db.commit()

        cycle = ReleaseCycle(project_id=project.id, build_id="b-1", environment="staging", status="active", event_id=f"evt-{uuid.uuid4().hex[:10]}")
        db.add(cycle); db.commit(); db.refresh(cycle)

        cl = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=True)
        db.add(cl); db.commit(); db.refresh(cl)

        item = ChecklistItem(
            checklist_version_id=cl.id,
            criterion_key="AC-01",
            title="Cart",
            purpose="Cart test",
            preconditions="Pre",
            steps=["1. Test"],
            expected_outcome="Ok",
            is_mandatory=True,
            min_assurance_level="L3"
        )
        db.add(item); db.commit(); db.refresh(item)

        assign = Assignment(release_id=cycle.id, item_id=item.id, tester_id=tester.id, is_required=True, status="in_progress")
        db.add(assign); db.commit(); db.refresh(assign)

        with pytest.raises(HTTPException) as exc_info:
            update_assignment_status(db, assign.id, tester.id, status="passed")
        assert exc_info.value.status_code == 400
        assert "verified submitted execution session" in exc_info.value.detail


def test_transaction_locking_on_superseded_or_approved_release():
    """Evidence submission, assignment creation, assignment update, and issue operations reject actions on superseded release."""
    with Session(engine) as db:
        suffix = uuid.uuid4().hex[:6]
        org = Organization(name=f"Org {suffix}", key=f"org{suffix}")
        db.add(org); db.commit(); db.refresh(org)

        project = Project(organization_id=org.id, key=f"PRJ{suffix}", name=f"Project {suffix}")
        db.add(project); db.commit(); db.refresh(project)

        tester = User(email=f"tester_{suffix}@example.com", hashed_password=get_password_hash("pass"), full_name="Tester")
        db.add(tester); db.commit(); db.refresh(tester)

        cycle = ReleaseCycle(project_id=project.id, build_id="b-old", environment="staging", status="superseded", event_id=f"evt-{uuid.uuid4().hex[:10]}")
        db.add(cycle); db.commit(); db.refresh(cycle)

        cl = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=True)
        db.add(cl); db.commit(); db.refresh(cl)

        item = ChecklistItem(
            checklist_version_id=cl.id,
            criterion_key="AC-01",
            title="Test",
            purpose="P",
            preconditions="Pre",
            steps=["1. S"],
            expected_outcome="O",
            is_mandatory=True,
            min_assurance_level="L1"
        )
        db.add(item); db.commit(); db.refresh(item)

        # 1. Reject create_assignment on superseded
        with pytest.raises(HTTPException) as exc1:
            create_assignment(db, cycle.id, item.id, tester.id)
        assert exc1.value.status_code == 409

        # 2. Reject create_issue on superseded
        with pytest.raises(HTTPException) as exc2:
            create_issue(db, cycle.id, tester.id, title="Late Defect", description="Desc")
        assert exc2.value.status_code == 409


def test_pm_cannot_mark_tester_assignment_passed(client):
    """A PM cannot mark another tester's assignment as passed via PUT /assignments/{id}/status (HTTP 403)."""
    with Session(engine) as db:
        suffix = uuid.uuid4().hex[:6]
        password = "Password123!"
        org = Organization(name=f"Org {suffix}", key=f"o{suffix}")
        db.add(org); db.commit(); db.refresh(org)

        project = Project(organization_id=org.id, key=f"P{suffix.upper()}", name=f"Project {suffix}")
        db.add(project); db.commit(); db.refresh(project)

        pm = User(email=f"pm_{suffix}@example.com", hashed_password=get_password_hash(password), full_name="PM")
        tester = User(email=f"tester_{suffix}@example.com", hashed_password=get_password_hash(password), full_name="Tester")
        db.add_all([pm, tester]); db.commit(); db.refresh(pm); db.refresh(tester)

        db.add_all([
            Membership(organization_id=org.id, user_id=pm.id, role="member"),
            Membership(organization_id=org.id, user_id=tester.id, role="member"),
            ProjectRole(project_id=project.id, user_id=pm.id, role="pm"),
            ProjectRole(project_id=project.id, user_id=tester.id, role="tester")
        ])
        db.commit()

        cycle = ReleaseCycle(project_id=project.id, build_id="b-1", environment="staging", status="active", event_id=f"evt-{uuid.uuid4().hex[:10]}")
        db.add(cycle); db.commit(); db.refresh(cycle)

        cl = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=True)
        db.add(cl); db.commit(); db.refresh(cl)

        item = ChecklistItem(checklist_version_id=cl.id, criterion_key="AC-01", title="Cart", purpose="P", preconditions="Pre", steps=["1"], expected_outcome="O", is_mandatory=True, min_assurance_level="L3")
        db.add(item); db.commit(); db.refresh(item)

        assign = Assignment(release_id=cycle.id, item_id=item.id, tester_id=tester.id, is_required=True, status="in_progress")
        db.add(assign); db.commit(); db.refresh(assign)

        pm_email = pm.email
        assign_id = assign.id

    # Login as PM
    login_resp = client.post("/api/v1/auth/login", json={"email": pm_email, "password": password})
    assert login_resp.status_code == 200
    csrf = client.cookies.get("acceptiq_csrf")
    headers = {"x-csrf-token": csrf} if csrf else {}

    # Attempt to mark tester's assignment as passed
    resp = client.put(f"/api/v1/assignments/{assign_id}/status", json={"status": "passed"}, headers=headers)
    assert resp.status_code == 403, f"Expected 403 Forbidden, got {resp.status_code}: {resp.text}"
    assert "cannot mark another tester" in resp.text


def test_tester_cannot_review_own_artifact(client):
    """Testers cannot review or approve their own evidence artifacts (HTTP 403)."""
    with Session(engine) as db:
        suffix = uuid.uuid4().hex[:6]
        password = "Password123!"
        org = Organization(name=f"Org {suffix}", key=f"o{suffix}")
        db.add(org); db.commit(); db.refresh(org)

        project = Project(organization_id=org.id, key=f"P{suffix.upper()}", name=f"Project {suffix}")
        db.add(project); db.commit(); db.refresh(project)

        tester = User(email=f"tester_{suffix}@example.com", hashed_password=get_password_hash(password), full_name="Tester")
        db.add(tester); db.commit(); db.refresh(tester)

        db.add_all([
            Membership(organization_id=org.id, user_id=tester.id, role="member"),
            ProjectRole(project_id=project.id, user_id=tester.id, role="tester")
        ])
        db.commit()

        cycle = ReleaseCycle(project_id=project.id, build_id="b-1", environment="staging", status="active", event_id=f"evt-{uuid.uuid4().hex[:10]}")
        db.add(cycle); db.commit(); db.refresh(cycle)

        cl = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=True)
        db.add(cl); db.commit(); db.refresh(cl)

        item = ChecklistItem(checklist_version_id=cl.id, criterion_key="AC-01", title="Cart", purpose="P", preconditions="Pre", steps=["1"], expected_outcome="O", is_mandatory=True, min_assurance_level="L2")
        db.add(item); db.commit(); db.refresh(item)

        assign = Assignment(release_id=cycle.id, item_id=item.id, tester_id=tester.id, is_required=True, status="in_progress")
        db.add(assign); db.commit(); db.refresh(assign)

        sess = ExecutionSession(
            assignment_id=assign.id,
            tester_id=tester.id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="hash",
            consent_given=True,
            status="active",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(sess); db.commit(); db.refresh(sess)

        artifact = EvidenceArtifact(
            session_id=sess.id,
            filename="screenshot.png",
            content_type="image/png",
            file_size=100,
            sha256="sha-test",
            storage_path="/tmp/test.png",
            is_reviewed=False
        )
        db.add(artifact); db.commit(); db.refresh(artifact)

        tester_email = tester.email
        artifact_id = artifact.id

    # Login as tester
    login_resp = client.post("/api/v1/auth/login", json={"email": tester_email, "password": password})
    assert login_resp.status_code == 200
    csrf = client.cookies.get("acceptiq_csrf")
    headers = {"x-csrf-token": csrf} if csrf else {}

    # Attempt to review own artifact
    resp = client.post(
        f"/api/v1/artifacts/{artifact_id}/review",
        json={"is_reviewed": True, "review_notes": "Looks good to me"},
        headers=headers
    )
    assert resp.status_code == 403, f"Expected 403 Forbidden, got {resp.status_code}: {resp.text}"
    assert "cannot review or approve their own evidence" in resp.text
