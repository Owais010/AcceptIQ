import os
import uuid
from datetime import datetime, timezone, timedelta
import pytest
from sqlmodel import Session, select
from fastapi.testclient import TestClient
from fastapi import HTTPException

from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Organization, Project, Membership, ProjectRole
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment, utc_now
from app.modules.evidence.models import ExecutionSession, EvidenceEvent
from app.modules.evidence.service import submit_session_and_evaluate
from app.modules.issues.models import IssueRecord
from app.modules.signoff.models import ApprovalRecord
from app.modules.signoff.engine import evaluate_readiness_gate
from app.modules.signoff.service import sign_off_release, reject_release, REPORTS_DIR

@pytest.fixture
def signoff_setup():
    with Session(engine) as db:
        owner = User(email="product-owner@shopflow.dev", hashed_password="pw", full_name="Product Owner", is_active=True)
        tester = User(email="tester@shopflow.dev", hashed_password="pw", full_name="UAT Tester", is_active=True)
        db.add(owner)
        db.add(tester)
        db.commit()
        db.refresh(owner)
        db.refresh(tester)

        org = Organization(name="ShopFlow Corp", slug="shopflow-corp", created_by_id=owner.id)
        db.add(org)
        db.commit()
        db.refresh(org)

        project = Project(
            name="ShopFlow Main",
            key="SHOP",
            staging_origin="http://localhost:4173",
            organization_id=org.id
        )
        db.add(project)
        db.commit()
        db.refresh(project)

        db.add(Membership(organization_id=org.id, user_id=owner.id, is_admin=False))
        db.add(ProjectRole(project_id=project.id, user_id=owner.id, role="owner"))
        db.add(Membership(organization_id=org.id, user_id=tester.id, is_admin=False))
        db.add(ProjectRole(project_id=project.id, user_id=tester.id, role="tester"))
        db.commit()

        cycle = ReleaseCycle(
            project_id=project.id,
            build_id="v2.0.0-build.202",
            commit_sha="ef015678ef01",
            event_id="deploy-signoff-001",
            status="active"
        )
        db.add(cycle)
        db.commit()
        db.refresh(cycle)

        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.commit()
        db.refresh(ver)

        item1 = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-05",
            title="Free delivery on orders above INR 1,000",
            expected_outcome="delivery_fee == 0 when subtotal >= 100000",
            min_assurance_level="L4",
            is_mandatory=True
        )
        item2 = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-13",
            title="Optional dark mode theme persistence",
            expected_outcome="theme preference retained",
            min_assurance_level="L1",
            is_mandatory=False
        )
        db.add(item1)
        db.add(item2)
        db.commit()
        db.refresh(item1)
        db.refresh(item2)

        assign1 = Assignment(
            release_id=cycle.id,
            item_id=item1.id,
            tester_id=tester.id,
            status="not_started"
        )
        assign2 = Assignment(
            release_id=cycle.id,
            item_id=item2.id,
            tester_id=tester.id,
            status="passed"
        )
        db.add(assign1)
        db.add(assign2)
        db.commit()
        db.refresh(assign1)
        db.refresh(assign2)

        return {
            "owner_id": owner.id,
            "tester_id": tester.id,
            "project_id": project.id,
            "cycle_id": cycle.id,
            "item1_id": item1.id,
            "item2_id": item2.id,
            "assign1_id": assign1.id,
            "assign2_id": assign2.id
        }

def test_readiness_gate_blocked_by_unpassed_mandatory_item(signoff_setup):
    with Session(engine) as db:
        is_ready, blockers, metrics = evaluate_readiness_gate(db, signoff_setup["cycle_id"])
        assert is_ready is False
        assert len(blockers) >= 1
        assert "AC-05" in blockers[0]
        assert "not passed" in blockers[0]

        # Verify sign_off raises 400
        with pytest.raises(HTTPException) as exc:
            sign_off_release(db, signoff_setup["cycle_id"], signoff_setup["owner_id"], "Sign-off attempt")
        assert exc.value.status_code == 400
        assert "Readiness gate failed" in exc.value.detail

def test_readiness_gate_blocked_by_open_critical_defect(signoff_setup):
    with Session(engine) as db:
        # Pass item1 with L4 session
        assign1 = db.get(Assignment, signoff_setup["assign1_id"])
        assign1.status = "passed"
        db.add(assign1)

        session = ExecutionSession(
            assignment_id=assign1.id,
            tester_id=signoff_setup["tester_id"],
            release_id=signoff_setup["cycle_id"],
            build_id="v2.0.0-build.202",
            token_hash="hash",
            consent_given=True,
            status="submitted",
            achieved_assurance_level="L4",
            verification_status="verified",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(session)

        # File an open critical defect
        issue = IssueRecord(
            release_id=signoff_setup["cycle_id"],
            reporter_id=signoff_setup["tester_id"],
            title="Checkout crashes on payment failure",
            severity="critical",
            status="open"
        )
        db.add(issue)
        db.commit()

        is_ready, blockers, metrics = evaluate_readiness_gate(db, signoff_setup["cycle_id"])
        assert is_ready is False
        assert any("CRITICAL" in b and "Checkout crashes" in b for b in blockers)

def test_readiness_gate_blocked_by_open_minor_defect(signoff_setup):
    with Session(engine) as db:
        assign1 = db.get(Assignment, signoff_setup["assign1_id"])
        assign1.status = "passed"
        db.add(assign1)

        session = ExecutionSession(
            assignment_id=assign1.id,
            tester_id=signoff_setup["tester_id"],
            release_id=signoff_setup["cycle_id"],
            build_id="v2.0.0-build.202",
            token_hash="hash",
            consent_given=True,
            status="submitted",
            achieved_assurance_level="L4",
            verification_status="verified",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(session)

        # File an open minor defect - ALL open defects must block readiness
        minor_issue = IssueRecord(
            release_id=signoff_setup["cycle_id"],
            reporter_id=signoff_setup["tester_id"],
            title="Slight typo in checkout confirmation text",
            severity="minor",
            status="open"
        )
        db.add(minor_issue)
        db.commit()

        is_ready, blockers, metrics = evaluate_readiness_gate(db, signoff_setup["cycle_id"])
        assert is_ready is False
        assert any("MINOR" in b and "typo" in b for b in blockers)

def test_readiness_gate_blocked_by_unsynced_issue(signoff_setup):
    with Session(engine) as db:
        assign1 = db.get(Assignment, signoff_setup["assign1_id"])
        assign1.status = "passed"
        db.add(assign1)

        session = ExecutionSession(
            assignment_id=assign1.id,
            tester_id=signoff_setup["tester_id"],
            release_id=signoff_setup["cycle_id"],
            build_id="v2.0.0-build.202",
            token_hash="hash",
            consent_given=True,
            status="submitted",
            achieved_assurance_level="L4",
            verification_status="verified",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(session)

        # Issue resolved locally but not yet synced to Jira (no external_key)
        unsynced_issue = IssueRecord(
            release_id=signoff_setup["cycle_id"],
            reporter_id=signoff_setup["tester_id"],
            title="Unsynced resolved defect",
            severity="major",
            status="resolved",
            external_key=None
        )
        db.add(unsynced_issue)
        db.commit()

        is_ready, blockers, metrics = evaluate_readiness_gate(db, signoff_setup["cycle_id"])
        assert is_ready is False
        assert any("Unsynchronized defect" in b for b in blockers)

def test_readiness_gate_blocked_by_assurance_shortfall(signoff_setup):
    with Session(engine) as db:
        assign1 = db.get(Assignment, signoff_setup["assign1_id"])
        assign1.status = "passed"
        db.add(assign1)

        # Session only achieved L2, but AC-05 requires L4
        session = ExecutionSession(
            assignment_id=assign1.id,
            tester_id=signoff_setup["tester_id"],
            release_id=signoff_setup["cycle_id"],
            build_id="v2.0.0-build.202",
            token_hash="hash",
            consent_given=True,
            status="submitted",
            achieved_assurance_level="L2",  # Shortfall!
            verification_status="verified",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(session)
        db.commit()

        is_ready, blockers, metrics = evaluate_readiness_gate(db, signoff_setup["cycle_id"])
        assert is_ready is False
        assert any("requires assurance L4, but only L2 was achieved" in b for b in blockers)

def test_successful_human_sign_off_and_pdf_generation(signoff_setup):
    with Session(engine) as db:
        # Unit fixture: persisted trusted event plus explicit tester submissions.
        assign1 = db.get(Assignment, signoff_setup["assign1_id"])
        item = db.get(ChecklistItem, assign1.item_id)
        item.verification_rule = {'trusted_event': 'order.checkout_calculated',
            'required_attributes': ['subtotal_minor', 'delivery_fee_minor'],
            'predicate': 'subtotal_minor > 100000 AND delivery_fee_minor == 0'}
        db.add(item)

        session = ExecutionSession(
            assignment_id=assign1.id,
            tester_id=signoff_setup["tester_id"],
            release_id=signoff_setup["cycle_id"],
            build_id="v2.0.0-build.202",
            token_hash="hash",
            consent_given=True,
            status="submitted",
            achieved_assurance_level="L4",
            verification_status="verified",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(session)
        db.flush()
        db.add(EvidenceEvent(session_id=session.id, event_id='signoff-unit-checkout',
            event_type='order.checkout_calculated', source='backend_webhook',
            trust_tier='authenticated_backend', hash='signoff-unit-event-hash',
            payload={'build_id': session.build_id, 'attributes': {'subtotal_minor': 100100, 'delivery_fee_minor': 0}}))
        optional = ExecutionSession(assignment_id=signoff_setup['assign2_id'],
            tester_id=signoff_setup['tester_id'], release_id=signoff_setup['cycle_id'],
            build_id=session.build_id, token_hash='optional-unit-session',
            expires_at=utc_now() + timedelta(hours=1))
        db.add(optional)
        db.commit()
        submit_session_and_evaluate(db, session.id, tester_attestation='passed')
        submit_session_and_evaluate(db, optional.id, tester_attestation='passed')

        is_ready, blockers, metrics = evaluate_readiness_gate(db, signoff_setup["cycle_id"])
        assert is_ready is True, blockers
        assert len(blockers) == 0

        # Human business owner signs off
        statement = "I formally approve Release v2.0.0 for production deployment. All acceptance criteria and L4 verified backend evidence have been inspected and satisfied."
        approval = sign_off_release(db, signoff_setup["cycle_id"], signoff_setup["owner_id"], statement)

        assert approval.action == "approved"
        assert approval.canonical_digest is not None
        assert len(approval.canonical_digest) == 64
        assert approval.report_path is not None

        # Check release updated
        cycle = db.get(ReleaseCycle, signoff_setup["cycle_id"])
        assert cycle.status == "approved"

        # Check files exist on disk and have non-zero content
        assert os.path.isfile(approval.report_path)
        assert os.path.getsize(approval.report_path) > 1000

        json_path = REPORTS_DIR / f"release_{cycle.id}_audit.json"
        assert json_path.is_file()
        assert json_path.stat().st_size > 500
        import hashlib
        import json
        contents = json_path.read_bytes()
        assert hashlib.sha256(contents).hexdigest() == approval.canonical_digest
        report = json.loads(contents)
        assert report['release']['status'] == cycle.status == 'approved'
        assert report['release']['build_id'] == cycle.build_id
        assert report['sign_off']['id'] == str(approval.id)
        assert {s['id'] for s in report['execution_sessions']} == {str(session.id), str(optional.id)}

def test_human_rejection_workflow(signoff_setup):
    with Session(engine) as db:
        reason = "Rejecting release due to visual layout regression observed on mobile safari."
        approval = reject_release(db, signoff_setup["cycle_id"], signoff_setup["owner_id"], reason)

        assert approval.action == "rejected"
        assert approval.statement == reason

        cycle = db.get(ReleaseCycle, signoff_setup["cycle_id"])
        assert cycle.status == "rejected"
