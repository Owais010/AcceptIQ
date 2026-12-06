"""
ACCEPTIQ V1.2 — Regression tests proving the 4 repaired evaluator outcomes
and tester attestation separation.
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

def test_repaired_case_1_unreviewed_artifact_rejected():
    """
    Case 1: Arbitrary unreviewed artifact is rejected for L2 verified.
    Only reviewed artifacts can satisfy L2 verified.
    """
    session = make_session()
    unreviewed_artifact = EvidenceArtifact(
        id=uuid.uuid4(),
        session_id=session.id,
        filename="dummy.png",
        content_type="image/png",
        sha256="abc123",
        storage_path="/tmp/dummy.png",
        is_reviewed=False
    )
    # Unreviewed artifact with min_required_level L2 -> insufficient
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L2",
        verification_rule=None,
        events=[],
        artifacts=[unreviewed_artifact]
    )
    assert status == "insufficient", f"Expected insufficient for unreviewed artifact, got {status}"
    assert achieved == "L1"
    assert "none have undergone required QA/lead review" in reason

    # Now review the artifact
    reviewed_artifact = EvidenceArtifact(
        id=uuid.uuid4(),
        session_id=session.id,
        filename="dummy.png",
        content_type="image/png",
        sha256="abc123",
        storage_path="/tmp/dummy.png",
        is_reviewed=True
    )
    achieved_rev, status_rev, reason_rev = evaluate_session_evidence(
        session=session,
        min_required_level="L2",
        verification_rule=None,
        events=[],
        artifacts=[reviewed_artifact]
    )
    assert (achieved_rev, status_rev) == ("L2", "verified"), f"Reviewed artifact should receive L2 verified, got {achieved_rev}, {status_rev}"

def test_repaired_case_2_single_browser_event_without_replay_rejected():
    """
    Case 2: Single browser event without replay context is rejected for L3 verified.
    Requires contextual replay stream (rrweb) or multi-action interactions.
    """
    session = make_session(consent_given=True)
    single_event = EvidenceEvent(
        id=uuid.uuid4(),
        session_id=session.id,
        trust_tier="browser_untrusted",
        event_type="page_view",
        payload={"url": "http://localhost/cart"}
    )
    # 1 browser event without replay -> insufficient for L3
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule=None,
        events=[single_event],
        artifacts=[]
    )
    assert status == "insufficient", f"Expected insufficient for single browser event, got {status}"
    assert "Single browser event without session replay" in reason

    # A marker without actual replay cannot establish L3.
    rrweb_event = EvidenceEvent(
        id=uuid.uuid4(),
        session_id=session.id,
        trust_tier="browser_untrusted",
        event_type="rrweb.batch_recorded",
        payload={"event_count": 10, "total_events": 10}
    )
    achieved_rrweb, status_rrweb, reason_rrweb = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule=None,
        events=[single_event, rrweb_event],
        artifacts=[]
    )
    assert status_rrweb == "insufficient"
    # Explicit synthetic schema content exercises the positive unit path.
    rrweb_event.payload = {"events": [
        {"type": 4, "data": {"href": "/cart"}, "timestamp": 100},
        {"type": 2, "data": {"node": {"type": 0, "id": 1, "childNodes": [{"type": 2, "id": 2, "tagName": "html"}]}}, "timestamp": 200}]}
    achieved_rrweb, status_rrweb, _ = evaluate_session_evidence(session, "L3", None, [single_event, rrweb_event], [])
    assert (achieved_rrweb, status_rrweb) == ("L3", "verified")

def test_repaired_case_3_passing_event_followed_by_contradiction():
    """
    Case 3: All correlated matching events are evaluated.
    Passing event followed by contradictory event produces inconsistent (verified defect).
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
    assert (achieved, status) == ("L4", "inconsistent"), f"Expected L4 inconsistent for contradictory events, got {achieved}, {status}"
    assert "violated rule" in reason

def test_repaired_case_4_empty_predicate_rejected():
    """
    Case 4: Backend event with empty or missing predicate cannot satisfy L4 verified.
    """
    session = make_session(build_id="v1.0.0")
    rule = {
        "trusted_event": "order.checkout_calculated",
        "predicate": "   "
    }
    evt = EvidenceEvent(
        id=uuid.uuid4(),
        session_id=session.id,
        trust_tier="authenticated_backend",
        event_type="order.checkout_calculated",
        payload={"build_id": "v1.0.0", "attributes": {"delivery_fee_minor": 0}}
    )
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L4",
        verification_rule=rule,
        events=[evt],
        artifacts=[]
    )
    assert status == "insufficient", f"Expected insufficient for empty predicate, got {status}"
    assert "requires a non-empty predicate" in reason
