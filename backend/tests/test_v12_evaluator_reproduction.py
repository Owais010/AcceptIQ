"""
ACCEPTIQ V1.2 — Regression tests verifying the 4 evaluator defect fixes:
1. Arbitrary artifact without review rejected from L2 verified
2. Single browser event without replay rejected from L3 verified
3. Passing backend event followed by contradictory event flagged as inconsistent
4. Backend event with empty predicate rejected from L4 verified
"""

import uuid
from datetime import datetime, timezone
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact
from app.modules.evidence.engine import evaluate_session_evidence

def make_session(build_id="v1.0.0", consent_given=True):
    now = datetime.now(timezone.utc)
    return ExecutionSession(
        id=uuid.uuid4(),
        assignment_id=uuid.uuid4(),
        tester_id=uuid.uuid4(),
        release_id=uuid.uuid4(),
        build_id=build_id,
        token_hash="hash",
        consent_given=consent_given,
        status="active",
        achieved_assurance_level="none",
        verification_status="no_evidence",
        started_at=now,
        expires_at=now
    )

def test_reproduce_case_1_arbitrary_artifact_without_review():
    """
    Case 1: Arbitrary artifact without review must be rejected from L2 verified.
    """
    session = make_session()
    artifact = EvidenceArtifact(
        id=uuid.uuid4(),
        session_id=session.id,
        filename="dummy.png",
        content_type="image/png",
        sha256="abc123",
        storage_path="/tmp/dummy.png",
        is_reviewed=False
    )
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L2",
        verification_rule=None,
        events=[],
        artifacts=[artifact]
    )
    assert (achieved, status) == ("L1", "insufficient"), "Unreviewed artifact must not receive L2 verified"
    assert "none have undergone required QA/lead review" in reason

def test_reproduce_case_2_single_browser_event_without_replay():
    """
    Case 2: Single browser event without replay must be rejected from L3 verified.
    """
    session = make_session(consent_given=True)
    single_event = EvidenceEvent(
        id=uuid.uuid4(),
        session_id=session.id,
        trust_tier="browser_untrusted",
        event_type="page_view",
        payload={"url": "http://localhost/cart"}
    )
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule=None,
        events=[single_event],
        artifacts=[]
    )
    assert (achieved, status) == ("L1", "insufficient"), "Single browser event without replay must not receive L3 verified"
    assert "without session replay" in reason

def test_reproduce_case_3_passing_event_followed_by_contradictory_event():
    """
    Case 3: Passing backend event followed by contradictory event must be evaluated as inconsistent.
    """
    session = make_session(build_id="v1.0.0")
    rule = {
        "trusted_event": "order.checkout_calculated",
        "predicate": "delivery_fee_minor == 0"
    }
    evt_passing = EvidenceEvent(
        id=uuid.uuid4(),
        session_id=session.id,
        trust_tier="authenticated_backend",
        event_type="order.checkout_calculated",
        payload={"build_id": "v1.0.0", "attributes": {"delivery_fee_minor": 0}}
    )
    evt_contradictory = EvidenceEvent(
        id=uuid.uuid4(),
        session_id=session.id,
        trust_tier="authenticated_backend",
        event_type="order.checkout_calculated",
        payload={"build_id": "v1.0.0", "attributes": {"delivery_fee_minor": 8000}}
    )
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L4",
        verification_rule=rule,
        events=[evt_passing, evt_contradictory],
        artifacts=[]
    )
    assert (achieved, status) == ("L4", "inconsistent"), "Contradictory event must flag session inconsistent even if preceded by passing event"
    assert "violated rule" in reason

def test_reproduce_case_4_empty_predicate_receives_l4_verified():
    """
    Case 4: Backend event with an empty predicate must be rejected from L4 verified.
    """
    session = make_session(build_id="v1.0.0")
    rule = {
        "trusted_event": "order.checkout_calculated",
        "predicate": ""  # EMPTY PREDICATE!
    }
    evt = EvidenceEvent(
        id=uuid.uuid4(),
        session_id=session.id,
        trust_tier="authenticated_backend",
        event_type="order.checkout_calculated",
        payload={"build_id": "v1.0.0", "attributes": {"unexpected_garbage": True}}
    )
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L4",
        verification_rule=rule,
        events=[evt],
        artifacts=[]
    )
    assert (achieved, status) == ("L4", "insufficient"), "Empty predicate must not receive L4 verified"
    assert "requires a non-empty predicate" in reason
