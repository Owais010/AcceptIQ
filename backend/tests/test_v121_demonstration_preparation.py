"""
ACCEPTIQ V1.2.1 DEMONSTRATION PREPARATION REGRESSION TESTS

Verifies:
1. Structural schema validation for L3 rrweb recording.
2. BA approval and activation enforcement for heuristic verification rules.
3. Every required assignment is evaluated and included in readiness metrics.
4. Elimination of hardcoded password fallbacks from distributed tests.
5. Live AI extraction fail-closed policy without credentials.
"""

import uuid
from pathlib import Path
from datetime import timedelta
import pytest
from sqlmodel import Session, select
from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.releases.service import activate_checklist_item_rule
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, utc_now
from app.modules.evidence.engine import evaluate_session_evidence, check_meaningful_rrweb
from app.modules.signoff.engine import evaluate_readiness_gate
from app.modules.requirements.ai import extract_criteria_live, AIProviderError

def test_l3_structural_rrweb_validation():
    # 1. Reject invalid event type
    invalid_events = [
        {"type": 99, "data": {}, "timestamp": 12345},
        {"type": 2, "data": {}, "timestamp": 12346}
    ]
    evt_invalid = EvidenceEvent(
        session_id=uuid.uuid4(),
        event_id="rrweb-test-1",
        source="browser_rrweb",
        event_type="rrweb.batch_recorded",
        trust_tier="browser_untrusted",
        occurred_at=utc_now(),
        payload={"total_events": 2, "events": invalid_events},
        hash="hash1"
    )
    assert check_meaningful_rrweb([evt_invalid]) is False

    # 2. Reject payload without snapshot/mutation event
    no_snapshot_events = [
        {"type": 0, "data": {}, "timestamp": 100},
        {"type": 1, "data": {}, "timestamp": 200}
    ]
    evt_no_snap = EvidenceEvent(
        session_id=uuid.uuid4(),
        event_id="rrweb-test-2",
        source="browser_rrweb",
        event_type="rrweb.batch_recorded",
        trust_tier="browser_untrusted",
        occurred_at=utc_now(),
        payload={"total_events": 2, "events": no_snapshot_events},
        hash="hash2"
    )
    assert check_meaningful_rrweb([evt_no_snap]) is False

    # 3. Accept valid rrweb stream with FullSnapshot
    valid_rrweb = [
        {"type": 4, "data": {"href": "/shop"}, "timestamp": 100},
        {"type": 2, "data": {"node": {"type": 0, "id": 1, "childNodes": [{"type": 2, "id": 2, "tagName": "html"}]}}, "timestamp": 200}
    ]
    evt_valid = EvidenceEvent(
        session_id=uuid.uuid4(),
        event_id="rrweb-test-3",
        source="browser_rrweb",
        event_type="rrweb.batch_recorded",
        trust_tier="browser_untrusted",
        occurred_at=utc_now(),
        payload={"total_events": 2, "events": valid_rrweb},
        hash="hash3"
    )
    assert check_meaningful_rrweb([evt_valid]) is True

def test_heuristic_rule_ba_activation_enforced():
    with Session(engine) as db:
        user = User(email=f"tester-{uuid.uuid4().hex[:6]}@example.com", hashed_password="pw", is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)

        org = Organization(name="Rule Org", slug=f"rule-org-{uuid.uuid4().hex[:6]}", created_by_id=user.id)
        db.add(org)
        db.commit()
        db.refresh(org)

        project = Project(name="Rule Proj", key="RL", organization_id=org.id,
                          backend_signing_secret='synthetic-qa-instrumentation-secret')
        db.add(project)
        db.commit()
        db.refresh(project)

        cycle = ReleaseCycle(
            project_id=project.id,
            build_id="v1.0-rule",
            status="active",
            event_id=f"evt-{uuid.uuid4().hex[:8]}"
        )
        db.add(cycle)
        db.commit()
        db.refresh(cycle)

        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.commit()
        db.refresh(ver)

        # Unactivated heuristic rule
        item = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-TEST",
            title="Test Rule Item",
            purpose='Verify the QA completed event', preconditions='Synthetic event producer configured',
            steps=['Execute synthetic QA workflow', 'Inspect completed event status'], boundary_case='ok succeeds; error fails',
            expected_outcome="outcome",
            min_assurance_level="L4",
            is_mandatory=True,
            verification_rule={
                "trusted_event": "order.completed",
                "predicate": "status == 'ok'",
                'required_attributes': ['status'], 'provenance': {'kind': 'synthetic_qa_fixture'},
                'boundary_cases': [{'payload': {'status': 'ok'}, 'expected': True},
                                   {'payload': {'status': 'error'}, 'expected': False}],
                "is_heuristic_rule": True,
                "requires_ba_review": True,
                "activated": False
            }
        )
        db.add(item)
        db.commit()
        db.refresh(item)

        assign = Assignment(
            release_id=cycle.id,
            item_id=item.id,
            tester_id=user.id,
            status="passed",
            is_required=True
        )
        db.add(assign)
        db.commit()
        db.refresh(assign)

        session = ExecutionSession(
            assignment_id=assign.id,
            tester_id=user.id,
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="hash",
            consent_given=True,
            status="submitted",
            achieved_assurance_level="L4",
            verification_status="verified",
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(session)
        db.commit()

        # Gate MUST be blocked because rule is not activated by BA
        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert is_ready is False
        assert any("requires Business Analyst review and activation" in b for b in blockers)

        # Published content cannot be activated in place: create/review/publish a separate revision.
        from app.modules.releases.governance import revise_checklist, rule_digest, publish_reviewed_checklist
        revision = revise_checklist(db, cycle.id, user.id)
        revised_item = db.exec(select(ChecklistItem).where(ChecklistItem.checklist_version_id == revision.id)).one()
        activate_checklist_item_rule(db, cycle.id, revised_item.id, user.id,
                                    expected_digest=rule_digest(revised_item), confirm_instrumentation=True)
        publish_reviewed_checklist(db, cycle.id, user.id)

        # Gate now passes rule activation check
        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert not any("requires Business Analyst review and activation" in b for b in blockers)

def test_every_required_assignment_included_in_readiness():
    with Session(engine) as db:
        user1 = User(email=f"t1-{uuid.uuid4().hex[:6]}@example.com", hashed_password="pw", is_active=True)
        user2 = User(email=f"t2-{uuid.uuid4().hex[:6]}@example.com", hashed_password="pw", is_active=True)
        db.add_all([user1, user2])
        db.commit()

        org = Organization(name="Assign Org", slug=f"asg-{uuid.uuid4().hex[:6]}", created_by_id=user1.id)
        db.add(org)
        db.commit()

        project = Project(name="Assign Proj", key="ASG", organization_id=org.id)
        db.add(project)
        db.commit()

        cycle = ReleaseCycle(project_id=project.id, build_id="v1.0-asg", status="active", event_id=f"evt-{uuid.uuid4().hex[:8]}")
        db.add(cycle)
        db.commit()

        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.commit()

        item = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-ASG",
            title="Assignment Test",
            expected_outcome="outcome",
            min_assurance_level="L1",
            is_mandatory=True
        )
        db.add(item)
        db.commit()

        # Two required assignments
        a1 = Assignment(release_id=cycle.id, item_id=item.id, tester_id=user1.id, status="passed", is_required=True)
        a2 = Assignment(release_id=cycle.id, item_id=item.id, tester_id=user2.id, status="in_progress", is_required=True)
        db.add_all([a1, a2])
        db.commit()
        for tester in (user1, user2):
            db.add(Membership(organization_id=org.id, user_id=tester.id))
            db.add(ProjectRole(project_id=project.id, user_id=tester.id, role="tester"))
        session = ExecutionSession(assignment_id=a1.id, tester_id=user1.id, release_id=cycle.id,
            build_id=cycle.build_id, token_hash=uuid.uuid4().hex, expires_at=utc_now() + timedelta(hours=1))
        db.add(session)
        db.commit()
        from app.modules.evidence.service import submit_session_and_evaluate
        submit_session_and_evaluate(db, session.id, tester_attestation="passed")

        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert is_ready is False
        assert metrics["total_required_assignments"] == 2
        assert metrics["passed_required_assignments"] == 1
        assert any(f"tester ({str(user2.id)[:8]}) is not passed" in b for b in blockers)

def test_no_hardcoded_passwords_in_distributed_tests():
    frontend_tests_dir = Path(__file__).resolve().parents[2] / "frontend" / "tests"
    assert frontend_tests_dir.exists()

    forbidden_tokens = ["DemoAcceptIQ2026!", "tops0scTEVw8HAg7FzWsw19ToVNUAAQ9"]

    for spec_file in frontend_tests_dir.glob("*.spec.ts"):
        content = spec_file.read_text(encoding="utf-8")
        for token in forbidden_tokens:
            assert token not in content, f"Hardcoded password '{token}' found in {spec_file.name}!"

def test_ai_mode_provider_failure_resilience(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(AIProviderError) as exc_info:
        extract_criteria_live("Some BRD text", provider="openai")
    assert "OPENAI_API_KEY is not configured" in str(exc_info.value)
    assert "Live mode strictly refuses to execute without real credentials" in str(exc_info.value)
