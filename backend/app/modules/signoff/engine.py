import uuid
from typing import Dict, Any, List, Tuple
from sqlmodel import Session, select
from sqlalchemy import text

from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.evidence.models import ExecutionSession, EvidenceArtifact, EvidenceEvent
from app.modules.evidence.engine import evaluate_session_evidence
from app.modules.releases.eligibility import eligible_tester, eligible_tester_ids_for_project
from app.modules.issues.models import IssueRecord

ASSURANCE_TIER_RANK = {
    "none": 0,
    "L1": 1,
    "L2": 2,
    "L3": 3,
    "L4": 4
}

def evaluate_readiness_gate(
    db: Session,
    release_id: uuid.UUID
) -> Tuple[bool, List[str], Dict[str, Any]]:
    """
    Deterministically evaluates whether a release cycle satisfies all gates to proceed
    to human business owner sign-off.
    Must be called inside an active transaction.
    """
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        return False, ["Release cycle not found."], {}

    if cycle.status == "superseded":
        return False, ["Release cycle has been superseded by a newer deployment and cannot proceed to sign-off."], {}

    if cycle.status == "rejected":
        return False, ["Release cycle has been marked as rejected."], {}

    # 1. Fetch latest published checklist version
    checklist_ver = db.exec(
        select(ChecklistVersion)
        .where(ChecklistVersion.release_id == cycle.id)
        .where(ChecklistVersion.is_published == True)
        .order_by(ChecklistVersion.version_number.desc())
    ).first()

    if not checklist_ver:
        return False, ["No published checklist exists for this release cycle."], {}

    items = db.exec(
        select(ChecklistItem)
        .where(ChecklistItem.checklist_version_id == checklist_ver.id)
    ).all()

    all_cycle_versions = db.exec(
        select(ChecklistVersion).where(ChecklistVersion.release_id == cycle.id)
    ).all()
    all_cycle_items = db.exec(
        select(ChecklistItem).where(
            ChecklistItem.checklist_version_id.in_([cv.id for cv in all_cycle_versions])
        )
    ).all() if all_cycle_versions else []
    item_key_by_id = {it.id: it.criterion_key for it in all_cycle_items}

    current_item_ids = [item.id for item in items]
    assignments = db.exec(
        select(Assignment)
        .where(Assignment.release_id == cycle.id)
        .where(Assignment.status != "removed", Assignment.item_id.in_(current_item_ids))
    ).all() if current_item_ids else []

    prior_version_assignments = db.exec(
        select(Assignment)
        .where(Assignment.release_id == cycle.id)
        .where(Assignment.status != "removed", Assignment.item_id.notin_(current_item_ids))
    ).all() if current_item_ids else []

    # Group assignments by item_id to properly handle multi-tester assignments
    item_assignments_map: Dict[uuid.UUID, List[Assignment]] = {}
    for a in assignments:
        item_assignments_map.setdefault(a.item_id, []).append(a)

    from sqlalchemy import or_
    # Query issues for this release cycle PLUS any open/unresolved defects on prior cycles of this project (NEW-006)
    issues = db.exec(
        select(IssueRecord)
        .join(ReleaseCycle, ReleaseCycle.id == IssueRecord.release_id)
        .where(
            ReleaseCycle.project_id == cycle.project_id,
            or_(IssueRecord.release_id == cycle.id, IssueRecord.status.notin_(["resolved", "closed"]))
        )
    ).all()

    blockers: List[str] = []
    
    total_items = len(items)
    mandatory_items = [item for item in items if item.is_mandatory]
    
    # Check: Empty mandatory scope or empty checklist
    if total_items == 0:
        blockers.append("Release checklist contains zero criteria. Checklist cannot be empty.")
    if len(mandatory_items) == 0:
        blockers.append("Empty mandatory scope: Release checklist must contain at least one mandatory requirement.")

    # Check: Mandatory requirements coverage against the active approved DocumentVersion
    doc_ver = None
    if cycle.document_version_id:
        doc_ver = db.get(DocumentVersion, cycle.document_version_id)
    if not doc_ver:
        doc_ver = db.exec(
            select(DocumentVersion)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(Document.project_id == cycle.project_id, DocumentVersion.is_approved == True)
            .order_by(DocumentVersion.created_at.desc())
        ).first()

    has_project_docs = db.exec(select(Document).where(Document.project_id == cycle.project_id)).first()

    if doc_ver:
        if not doc_ver.is_approved:
            blockers.append("Unapproved requirement scope: Requirement document version is a draft and has not been approved.")

        latest_approved_doc_ver = db.exec(
            select(DocumentVersion)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(Document.project_id == cycle.project_id, DocumentVersion.is_approved == True)
            .order_by(DocumentVersion.version_number.desc(), DocumentVersion.created_at.desc())
        ).first()

        if latest_approved_doc_ver and doc_ver.id != latest_approved_doc_ver.id and doc_ver.version_number < latest_approved_doc_ver.version_number:
            blockers.append(f"Superseded baseline: Release cycle is linked to baseline v{doc_ver.version_number}, but baseline v{latest_approved_doc_ver.version_number} has superseded it. Re-baseline and publish an updated checklist.")

        doc_mandatory_keys = set()
        if doc_ver.criteria_snapshot and isinstance(doc_ver.criteria_snapshot, list):
            for c in doc_ver.criteria_snapshot:
                if isinstance(c, dict) and c.get("is_mandatory", True):
                    k = c.get("key")
                    if k:
                        doc_mandatory_keys.add(k)

        # Also always query AcceptanceCriterion table directly for the document
        crits = db.exec(
            select(AcceptanceCriterion)
            .where(AcceptanceCriterion.document_id == doc_ver.document_id)
        ).all()
        for c in crits:
            if c.is_mandatory and c.key:
                doc_mandatory_keys.add(c.key)

        checklist_keys = {item.criterion_key for item in items if item.criterion_key}
        missing_keys = doc_mandatory_keys - checklist_keys
        if missing_keys:
            missing_sorted = ", ".join(sorted(list(missing_keys)))
            blockers.append(
                f"Mandatory requirements coverage gap: Approved document version defines mandatory criteria ({missing_sorted}) that are missing from the published checklist."
            )
    elif cycle.status == "awaiting_requirements" or cycle.document_version_id or has_project_docs:
        blockers.append("Missing approved requirement scope: Release cycle is not linked to an approved requirement document version.")

    passed_mandatory_count = 0
    passed_total_count = 0
    required_assignment_ids = set()
    verified_assignment_ids = set()
    assurance_reductions: List[Dict[str, Any]] = []

    from app.modules.releases.governance import batch_resolve_proposed_assurance_levels

    proposed_levels = batch_resolve_proposed_assurance_levels(db, items)
    eligible_tester_ids = eligible_tester_ids_for_project(db, cycle.project_id, [a.tester_id for a in assignments])

    all_assign_ids = list({a.id for a in assignments} | {a.id for a in prior_version_assignments})
    sessions_by_assignment: Dict[uuid.UUID, List[ExecutionSession]] = {}
    if all_assign_ids:
        all_sessions = db.exec(
            select(ExecutionSession)
            .where(ExecutionSession.assignment_id.in_(all_assign_ids))
            .order_by(ExecutionSession.started_at.desc(), ExecutionSession.id.desc())
        ).all()
        for sess in all_sessions:
            sessions_by_assignment.setdefault(sess.assignment_id, []).append(sess)

    artifact_session_ids = set()
    event_session_ids = set()
    for item in items:
        assigns = item_assignments_map.get(item.id, [])
        req_ids = {a.id for a in assigns if a.is_required}
        if not req_ids and item.is_mandatory:
            req_ids = {a.id for a in assigns}
        for a in assigns:
            a_sessions = sessions_by_assignment.get(a.id, [])
            for sess in a_sessions:
                if sess.achieved_assurance_level in ("L2", "L3", "L4"):
                    artifact_session_ids.add(sess.id)
            if a.id in req_ids and a_sessions:
                latest_s = a_sessions[0]
                artifact_session_ids.add(latest_s.id)
                event_session_ids.add(latest_s.id)

    artifacts_by_session: Dict[uuid.UUID, List[EvidenceArtifact]] = {}
    if artifact_session_ids:
        for art in db.exec(select(EvidenceArtifact).where(EvidenceArtifact.session_id.in_(list(artifact_session_ids)))).all():
            artifacts_by_session.setdefault(art.session_id, []).append(art)

    events_by_session: Dict[uuid.UUID, List[EvidenceEvent]] = {}
    if event_session_ids:
        for ev in db.exec(select(EvidenceEvent).where(EvidenceEvent.session_id.in_(list(event_session_ids)))).all():
            events_by_session.setdefault(ev.session_id, []).append(ev)

    # Check 1: Multi-Tester Assignment Evaluation & Assurance Verification
    for item in items:
        item_blocker_start = len(blockers)
        proposed_level = proposed_levels.get(item.id, "L4")
        if ASSURANCE_TIER_RANK.get(item.min_assurance_level, 0) < ASSURANCE_TIER_RANK.get(proposed_level, 4):
            assurance_reductions.append({
                "criterion_key": item.criterion_key,
                "proposed_assurance_level": proposed_level,
                "min_assurance_level": item.min_assurance_level,
                "justification": ((item.verification_rule or {}).get("assurance_justification") or "").strip(),
            })
        # Check rule activation: Heuristic rules requiring BA review must be activated by a BA before release approval
        if item.verification_rule and isinstance(item.verification_rule, dict):
            if item.verification_rule.get("requires_ba_review", False) and not item.verification_rule.get("activated", False):
                blockers.append(
                    f"Heuristic verification rule for scenario [{item.criterion_key}] requires Business Analyst review and activation before release approval."
                )

        assigns = item_assignments_map.get(item.id, [])
        required_assigns = [a for a in assigns if a.is_required]
        # If no assignments are explicitly marked required, all assignments for mandatory items are required
        if not required_assigns and item.is_mandatory:
            required_assigns = assigns

        required_assignment_ids.update(a.id for a in required_assigns)

        if item.is_mandatory and not assigns:
            blockers.append(f"Mandatory item [{item.criterion_key}] '{item.title}' has no assigned testers.")

        # Check assurance and evidence across all assigned sessions for this item
        required_rank = ASSURANCE_TIER_RANK.get(item.min_assurance_level, 99)
        for a in assigns:
            assignment_blocker_start = len(blockers)
            sessions = sessions_by_assignment.get(a.id, [])

            # Contradictory outcome defect check across all sessions
            for s in sessions:
                if s.verification_status == "inconsistent":
                    has_verified_retest = any(
                        other.verification_status == "verified" and other.build_id == cycle.build_id and other.started_at > s.started_at
                        for other in sessions
                    )
                    if not (has_verified_retest and a.status == "passed"):
                        blockers.append(
                            f"Contradictory outcome / defect detected in session {str(s.id)[:8]} for [{item.criterion_key}]: {s.verification_reason or 'rule violation'}"
                        )

                # Check unreviewed artifacts claiming compliance
                if s.achieved_assurance_level in ("L2", "L3", "L4"):
                    sess_artifacts = artifacts_by_session.get(s.id, [])
                    if sess_artifacts and not any(art.is_reviewed for art in sess_artifacts) and s.achieved_assurance_level == "L2":
                        blockers.append(
                            f"Unreviewed artifact in session {str(s.id)[:8]} for [{item.criterion_key}]: Artifacts must be reviewed by QA/lead before sign-off."
                        )

            # Comprehensive verification gate across EVERY required assignment (mandatory or optional)
            if a in required_assigns:
                if a.tester_id not in eligible_tester_ids:
                    blockers.append(f"Required assignment on [{item.criterion_key}] has an inactive or no longer eligible tester.")
                if a.status != "passed":
                    blockers.append(
                        f"Required assignment on [{item.criterion_key}] for tester ({str(a.tester_id)[:8]}) is not passed (status: {a.status})."
                    )

                latest_session = sessions[0] if sessions else None
                if not latest_session:
                    blockers.append(
                        f"Required item [{item.criterion_key}] assignment for tester ({str(a.tester_id)[:8]}) has no execution session."
                    )
                    continue

                if latest_session.tester_id != a.tester_id:
                    blockers.append(f"Required assignment on [{item.criterion_key}] session belongs to a different tester.")

                # 1. Require submitted session
                if latest_session.status != "submitted":
                    blockers.append(
                        f"Required assignment on [{item.criterion_key}] session ({str(latest_session.id)[:8]}) is {latest_session.status}, not submitted."
                    )

                # 2. Require matching build ID
                if latest_session.build_id != cycle.build_id:
                    blockers.append(
                        f"Required assignment on [{item.criterion_key}] session build ({latest_session.build_id}) does not match cycle build ({cycle.build_id})."
                    )

                # 3. Require matching cycle ID
                if latest_session.release_id != cycle.id:
                    blockers.append(
                        f"Required assignment on [{item.criterion_key}] session release ({str(latest_session.release_id)[:8]}) does not match cycle ({str(cycle.id)[:8]})."
                    )

                # 4. Synthetic fixture isolation: demo fixture evidence cannot qualify genuine non-demo releases
                if not cycle.is_demo_fixture and latest_session.is_demo_fixture:
                    blockers.append(
                        f"Synthetic fixture isolation violation: Required assignment on [{item.criterion_key}] session ({str(latest_session.id)[:8]}) is synthetic demo fixture evidence on a non-demo release."
                    )

                # 5. Require valid result and applicable verification status (must be verified; insufficient L4/L3/L2 must never satisfy)
                if latest_session.verification_status != "verified":
                    blockers.append(
                        f"Required assignment on [{item.criterion_key}] session ({str(latest_session.id)[:8]}) verification status is '{latest_session.verification_status}' (reason: {latest_session.verification_reason or 'unverified'}). Insufficient evidence cannot satisfy readiness."
                    )

                # 6. Check assurance level against policy required tier
                achieved_level = latest_session.achieved_assurance_level
                achieved_rank = ASSURANCE_TIER_RANK.get(achieved_level, 0)
                if achieved_rank < required_rank:
                    blockers.append(
                        f"Required assignment on [{item.criterion_key}] requires assurance {item.min_assurance_level}, but only {achieved_level} was achieved in session {str(latest_session.id)[:8]}."
                    )

                # A cached verdict is not proof: assess the persisted records again at sign-off.
                events = events_by_session.get(latest_session.id, [])
                artifacts = artifacts_by_session.get(latest_session.id, [])
                actual_level, actual_status, reason = evaluate_session_evidence(
                    latest_session, item.min_assurance_level, item.verification_rule,
                    events, artifacts, a.status)
                if actual_status != 'verified' or ASSURANCE_TIER_RANK.get(actual_level, 0) < required_rank:
                    blockers.append(f"Required assignment on [{item.criterion_key}] persisted evidence does not satisfy policy: {reason}")
                if len(blockers) == assignment_blocker_start:
                    verified_assignment_ids.add(a.id)

        if required_assigns and len(blockers) == item_blocker_start and all(a.id in verified_assignment_ids for a in required_assigns):
            passed_total_count += 1
            if item.is_mandatory:
                passed_mandatory_count += 1

    # Prior checklist revision failure / contradiction guard:
    # Revising a checklist and reducing assurance must never hide failed tests or inconsistent sessions from prior versions of the same cycle.
    from datetime import timezone
    def _as_utc(dt):
        return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt

    current_latest_verified_start: Dict[str, Any] = {}
    for item in items:
        assigns = item_assignments_map.get(item.id, [])
        passed_times = []
        for a in assigns:
            if a.status == "passed":
                latest_s = next(
                    (
                        s for s in sessions_by_assignment.get(a.id, [])
                        if s.build_id == cycle.build_id and s.verification_status == "verified"
                    ),
                    None,
                )
                if latest_s and latest_s.started_at:
                    passed_times.append(_as_utc(latest_s.started_at))
        if passed_times:
            current_latest_verified_start[item.criterion_key] = max(passed_times)

    for prev_a in prior_version_assignments:
        key = item_key_by_id.get(prev_a.item_id, str(prev_a.item_id)[:8])
        prev_sessions = sessions_by_assignment.get(prev_a.id, [])
        has_prior_contradiction = any(s.verification_status == "inconsistent" for s in prev_sessions)
        latest_retest = current_latest_verified_start.get(key)
        bad_times = [_as_utc(s.started_at) for s in prev_sessions if s.verification_status == "inconsistent" and s.started_at]
        if prev_a.status == "failed" and prev_a.updated_at:
            bad_times.append(_as_utc(prev_a.updated_at))
        latest_bad_time = max(bad_times) if bad_times else None
        superseded_by_retest = bool(latest_retest and latest_bad_time and latest_retest > latest_bad_time)
        if (prev_a.status == "failed" or has_prior_contradiction) and not superseded_by_retest:
            blockers.append(
                f"Prior failed or contradictory test on [{key}] remains unresolved; revising checklist or reducing assurance cannot bypass re-verification."
            )

    # Check 2: All Unresolved or Unsynced/Stale UAT Issues
    unresolved_issues = [
        iss for iss in issues
        if iss.status.lower() not in ("resolved", "closed")
    ]
    for iss in unresolved_issues:
        ref = iss.external_key or f"ID-{str(iss.id)[:8]}"
        blockers.append(f"Unresolved {iss.severity.upper()} defect [{ref}]: '{iss.title}' (status: {iss.status}). All UAT issues must be resolved before sign-off.")

    unsynced_issues = [
        iss for iss in issues
        if (not iss.external_key) or iss.status == "sync_failed" or iss.last_sync_error is not None or (isinstance(iss.sync_metadata, dict) and iss.sync_metadata.get("stale", False))
    ]
    for iss in unsynced_issues:
        ref = iss.external_key or f"ID-{str(iss.id)[:8]}"
        blockers.append(f"Unsynchronized defect [{ref}]: '{iss.title}' has not completed Jira synchronization (status: {iss.status}).")

    is_ready = len(blockers) == 0

    all_required_assigns = [a for a in assignments if a.id in required_assignment_ids]
    passed_required_assigns = [a for a in all_required_assigns if a.id in verified_assignment_ids]

    metrics = {
        "is_ready": is_ready,
        "total_items": total_items,
        "mandatory_count": len(mandatory_items),
        "passed_mandatory": passed_mandatory_count,
        "passed_total": passed_total_count,
        "total_required_assignments": len(all_required_assigns),
        "passed_required_assignments": len(passed_required_assigns),
        "open_defects_count": len(unresolved_issues),
        "critical_major_open": len([i for i in unresolved_issues if i.severity.lower() in ("critical", "major")]),
        "unsynced_count": len(unsynced_issues),
        "blockers_count": len(blockers),
        "assurance_reductions": assurance_reductions,
    }

    return is_ready, blockers, metrics
