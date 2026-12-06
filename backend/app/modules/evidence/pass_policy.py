"""Authoritative eligibility for the tester's explicit pass decision."""
from datetime import timezone

from sqlmodel import select

from app.modules.evidence.engine import evaluate_session_evidence
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact, utc_now
from app.modules.releases.eligibility import eligible_tester


def pass_eligibility(db, assignment, cycle, item, actor_id, *, preloaded_session=None, preloaded_events=None, preloaded_artifacts=None):
    def decision(allowed, reason, session=None):
        return {"allowed": allowed, "reason": reason,
                "session_id": str(session.id) if session else None,
                "build_id": cycle.build_id, "required_level": item.min_assurance_level if item else None}

    if assignment.tester_id != actor_id or not eligible_tester(db, cycle.project_id, actor_id):
        return decision(False, "Only the currently eligible assigned tester may attest a pass.")
    if assignment.status == "removed" or cycle.status in {"approved", "superseded", "rejected"}:
        return decision(False, "This assignment or release is closed.")
    if not item:
        return decision(False, "Assignment requirement policy is unavailable.")
    session = preloaded_session if preloaded_session is not None else db.exec(
        select(ExecutionSession).where(ExecutionSession.assignment_id == assignment.id)
        .order_by(ExecutionSession.started_at.desc(), ExecutionSession.id.desc())
    ).first()
    if not session:
        return decision(False, "Cannot mark assignment as passed without a verified submitted execution session. Start an execution session first.")
    if (session.release_id != cycle.id or session.build_id != cycle.build_id
            or session.tester_id != actor_id or (session.is_demo_fixture and not cycle.is_demo_fixture)):
        return decision(False, "Latest execution does not match this tester, release and build.", session)
    # L1 is explicitly self-reported; the human decision supplies its evidence.
    if item.min_assurance_level == "L1" and session.status == "active":
        if session.expires_at.replace(tzinfo=timezone.utc) < utc_now():
            return decision(False, "Execution session has expired.", session)
        return decision(True, "L1 self-report only: no independent execution or backend outcome verification.", session)
    if session.status != "submitted":
        return decision(False, "Submit evidence for the latest execution before attesting a pass.", session)
    if session.verification_status != "verified":
        return decision(False, session.verification_reason or "Latest execution evidence is not verified.", session)
    events = preloaded_events if preloaded_events is not None else db.exec(select(EvidenceEvent).where(EvidenceEvent.session_id == session.id)).all()
    artifacts = preloaded_artifacts if preloaded_artifacts is not None else db.exec(select(EvidenceArtifact).where(EvidenceArtifact.session_id == session.id)).all()
    achieved, status, reason = evaluate_session_evidence(
        session, item.min_assurance_level, item.verification_rule, events, artifacts, "passed")
    ranks = {"none": 0, "L1": 1, "L2": 2, "L3": 3, "L4": 4}
    allowed = status == "verified" and ranks.get(achieved, 0) >= ranks.get(item.min_assurance_level, 99)
    return decision(allowed, reason, session)
