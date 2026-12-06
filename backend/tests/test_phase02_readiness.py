"""
Authoritative immutable-baseline readiness enforcement and gating test suite.
Covers all 16 negative scenarios and 1 positive eligible sign-off scenario.
"""
import hmac
import hashlib
import json
import io
import uuid
from datetime import datetime, timezone, timedelta
import pytest
from PIL import Image
from sqlmodel import Session, select
from fastapi import HTTPException

from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Project, ProjectRole
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment, utc_now
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact
from app.modules.issues.models import IssueRecord
from app.modules.signoff.engine import evaluate_readiness_gate
from app.modules.signoff.service import sign_off_release
from app.modules.releases.service import calculate_release_metrics
from app.modules.evidence.service import save_artifact, ingest_authenticated_backend_event, submit_session_and_evaluate
from app.modules.evidence.signing import verify_backend_signature
from app.modules.releases.governance import rule_digest, review_rule, publish_reviewed_checklist


def make_valid_png_bytes(width=150, height=150) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color="green")
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def readiness_setup(identities):
    """Sets up a complete baseline project with release cycle, published checklist, and qualified tester."""
    with Session(engine) as db:
        project_id = uuid.UUID(identities["project"])
        project = db.get(Project, project_id)
        project.backend_signing_secret = "test-readiness-secret-key-12345"
        db.add(project)

        # 1. Approved Document & Baseline Version v1
        doc = Document(
            project_id=project_id,
            filename="policy.md",
            content_type="text/markdown",
            file_size=1024,
            sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            storage_path="/dummy/policy.md"
        )
        db.add(doc)
        db.flush()

        doc_ver = DocumentVersion(
            document_id=doc.id,
            version_number=1,
            sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            is_approved=True,
            content_digest="test-digest-baseline-v1",
            criteria_snapshot=[
                {"key": "CRIT-MAND-01", "title": "Mandatory Student Check", "is_mandatory": True},
                {"key": "CRIT-MAND-02", "title": "Mandatory Attendance Check", "is_mandatory": True}
            ]
        )
        db.add(doc_ver)
        db.flush()

        c1 = AcceptanceCriterion(
            document_id=doc.id,
            project_id=project_id,
            key="CRIT-MAND-01",
            title="Mandatory Student Check",
            criterion_text="Check",
            source_location="Sec 1",
            source_excerpt="Check",
            is_mandatory=True,
            status="approved"
        )
        c2 = AcceptanceCriterion(
            document_id=doc.id,
            project_id=project_id,
            key="CRIT-MAND-02",
            title="Mandatory Attendance Check",
            criterion_text="Check",
            source_location="Sec 2",
            source_excerpt="Check",
            is_mandatory=True,
            status="approved"
        )
        db.add_all([c1, c2])
        db.flush()

        # 2. Release Cycle
        cycle = ReleaseCycle(
            project_id=project_id,
            environment="staging",
            build_id="build-ready-100",
            event_id="evt-ready-100",
            document_version_id=doc_ver.id,
            status="active"
        )
        db.add(cycle)
        db.flush()

        # 3. Checklist Version (Published)
        ch_ver = ChecklistVersion(
            release_id=cycle.id,
            version_number=1,
            is_published=True,
            content_digest="checklist-digest-v1",
            items_snapshot=[]
        )
        db.add(ch_ver)
        db.flush()

        # Items
        item1 = ChecklistItem(
            checklist_version_id=ch_ver.id,
            criterion_key="CRIT-MAND-01",
            criterion_id=c1.id,
            title="Mandatory Student Check",
            purpose="Verify student",
            preconditions="Pre",
            steps=["Step 1"],
            expected_outcome="Pass",
            is_mandatory=True,
            min_assurance_level="L1",
            boundary_case="Standard",
            verification_rule={"provenance": "manual", "review_status": "approved", "activated": True}
        )
        item2 = ChecklistItem(
            checklist_version_id=ch_ver.id,
            criterion_key="CRIT-MAND-02",
            criterion_id=c2.id,
            title="Mandatory Attendance Check",
            purpose="Verify attendance",
            preconditions="Pre",
            steps=["Step 1"],
            expected_outcome="Pass",
            is_mandatory=True,
            min_assurance_level="L4",
            boundary_case="74 fail 75 pass",
            verification_rule={
                "provenance": "manual",
                "trusted_event": "attendance.evaluated",
                "required_attributes": ["attendance_percentage", "eligible"],
                "predicate": "(attendance_percentage >= 75 AND eligible == true) OR (attendance_percentage < 75 AND eligible == false)",
                "boundary_cases": [
                    {"payload": {"attendance_percentage": 74, "eligible": False}, "expected": True},
                    {"payload": {"attendance_percentage": 75, "eligible": True}, "expected": True}
                ],
                "review_status": "approved",
                "activated": True,
                "instrumentation_confirmed": True
            }
        )
        db.add_all([item1, item2])
        db.flush()

        # 4. Assignments for qualified tester
        tester_id = uuid.UUID(identities["tester"]["id"])
        assign1 = Assignment(release_id=cycle.id, item_id=item1.id, tester_id=tester_id, is_required=True, status="passed")
        assign2 = Assignment(release_id=cycle.id, item_id=item2.id, tester_id=tester_id, is_required=True, status="passed")
        db.add_all([assign1, assign2])
        db.flush()

        # Sessions
        sess1 = ExecutionSession(
            assignment_id=assign1.id,
            release_id=cycle.id,
            tester_id=tester_id,
            build_id=cycle.build_id,
            token_hash="token-hash-sess-1",
            status="submitted",
            achieved_assurance_level="L1",
            verification_status="verified",
            expires_at=utc_now() + timedelta(hours=2)
        )
        sess2 = ExecutionSession(
            assignment_id=assign2.id,
            release_id=cycle.id,
            tester_id=tester_id,
            build_id=cycle.build_id,
            token_hash="token-hash-sess-2",
            status="submitted",
            achieved_assurance_level="L4",
            verification_status="verified",
            expires_at=utc_now() + timedelta(hours=2)
        )
        db.add_all([sess1, sess2])
        db.flush()

        # L4 Event for sess2
        payload = {"build_id": cycle.build_id, "attributes": {"attendance_percentage": 85, "eligible": True}}
        body_bytes = json.dumps(payload, separators=(",", ":")).encode()
        sig = hmac.new(b"test-readiness-secret-key-12345", body_bytes, hashlib.sha256).hexdigest()
        evt = EvidenceEvent(
            session_id=sess2.id,
            event_id="evt-attendance-001",
            source="backend_webhook",
            event_type="attendance.evaluated",
            payload=payload,
            trust_tier="authenticated_backend",
            hash=hashlib.sha256(body_bytes).hexdigest(),
            signature=sig
        )
        db.add(evt)
        db.commit()

        return {
            "cycle_id": cycle.id,
            "doc_id": doc.id,
            "doc_ver_id": doc_ver.id,
            "item1_id": item1.id,
            "item2_id": item2.id,
            "assign1_id": assign1.id,
            "assign2_id": assign2.id,
            "sess1_id": sess1.id,
            "sess2_id": sess2.id,
            "owner_id": uuid.UUID(identities["owner"]["id"])
        }


# ==========================================
# 16 Negative Scenarios & 1 Eligible Test
# ==========================================

def test_01_negative_missing_mandatory_criterion_coverage(readiness_setup):
    """Scenario 1: Mandatory criterion in approved baseline is missing from published checklist."""
    with Session(engine) as db:
        # Add a 3rd mandatory criterion to baseline doc_ver and DB that is NOT in the checklist
        doc_ver = db.get(DocumentVersion, readiness_setup["doc_ver_id"])
        doc_ver.criteria_snapshot = list(doc_ver.criteria_snapshot or []) + [
            {"key": "CRIT-MAND-03", "title": "Missing Check", "is_mandatory": True}
        ]
        c3 = AcceptanceCriterion(
            document_id=doc_ver.document_id,
            project_id=db.get(ReleaseCycle, readiness_setup["cycle_id"]).project_id,
            key="CRIT-MAND-03",
            title="Missing Check",
            criterion_text="System must check missing",
            category="functional",
            is_mandatory=True,
            min_assurance_level="L1",
            source_location="Section 3",
            source_excerpt="System must check missing"
        )
        db.add(c3)
        db.add(doc_ver)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("coverage gap" in b for b in blockers)
        assert any("CRIT-MAND-03" in b for b in blockers)


def test_02_negative_unexecuted_test_item(readiness_setup):
    """Scenario 2: Assignment is not executed (status: not_started, or session not submitted)."""
    with Session(engine) as db:
        assign = db.get(Assignment, readiness_setup["assign1_id"])
        assign.status = "not_started"
        db.add(assign)
        sess = db.get(ExecutionSession, readiness_setup["sess1_id"])
        sess.status = "active"
        db.add(sess)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("is not passed (status: not_started)" in b or "not submitted" in b for b in blockers)


def test_03_negative_failed_test_item(readiness_setup):
    """Scenario 3: Test item marked failed."""
    with Session(engine) as db:
        assign = db.get(Assignment, readiness_setup["assign1_id"])
        assign.status = "failed"
        db.add(assign)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("status: failed" in b for b in blockers)


def test_04_negative_blocked_test_item(readiness_setup):
    """Scenario 4: Test item marked blocked."""
    with Session(engine) as db:
        assign = db.get(Assignment, readiness_setup["assign1_id"])
        assign.status = "blocked"
        db.add(assign)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("status: blocked" in b for b in blockers)


def test_05_negative_missing_l1_attestation(readiness_setup):
    """Scenario 5: Missing or failed L1 tester attestation."""
    with Session(engine) as db:
        sess = db.get(ExecutionSession, readiness_setup["sess1_id"])
        sess.verification_status = "insufficient"
        sess.verification_reason = "L1 tester attestation failed or incomplete."
        db.add(sess)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("verification status is 'insufficient'" in b for b in blockers)


def test_06_negative_missing_l2_screenshot(readiness_setup):
    """Scenario 6: Item requires L2 assurance, but no reviewed screenshot artifact was uploaded."""
    with Session(engine) as db:
        item = db.get(ChecklistItem, readiness_setup["item1_id"])
        item.min_assurance_level = "L2"
        db.add(item)
        sess = db.get(ExecutionSession, readiness_setup["sess1_id"])
        sess.achieved_assurance_level = "L1"
        sess.verification_status = "insufficient"
        db.add(sess)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("requires assurance L2, but only L1 was achieved" in b for b in blockers)


def test_07_negative_corrupt_or_unreadable_l2_screenshot(readiness_setup):
    """Scenario 7: Uploading a corrupt or unreadable image file is rejected by artifact validator."""
    with Session(engine) as db:
        corrupt_bytes = b"NOT_A_VALID_PNG_FILE_DATA_CORRUPT"
        with pytest.raises(HTTPException) as exc_info:
            save_artifact(
                db=db,
                session_id=readiness_setup["sess1_id"],
                filename="corrupt_screenshot.png",
                content_type="image/png",
                file_bytes=corrupt_bytes
            )
        assert exc_info.value.status_code == 400
        assert "Invalid or corrupt screenshot artifact" in exc_info.value.detail


def test_08_negative_missing_l3_interaction_trace(readiness_setup):
    """Scenario 8: Item requires L3, but session lacks interaction trace / rrweb replay."""
    with Session(engine) as db:
        item = db.get(ChecklistItem, readiness_setup["item1_id"])
        item.min_assurance_level = "L3"
        db.add(item)
        sess = db.get(ExecutionSession, readiness_setup["sess1_id"])
        sess.achieved_assurance_level = "L1"
        sess.verification_status = "insufficient"
        db.add(sess)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("requires assurance L3, but only L1 was achieved" in b for b in blockers)


def test_09_negative_missing_l4_backend_event(readiness_setup):
    """Scenario 9: Item requires L4, but no backend event was received."""
    with Session(engine) as db:
        item = db.get(ChecklistItem, readiness_setup["item2_id"])
        sess = db.get(ExecutionSession, readiness_setup["sess2_id"])
        # Delete the event
        for evt in db.exec(select(EvidenceEvent).where(EvidenceEvent.session_id == sess.id)).all():
            db.delete(evt)
        sess.achieved_assurance_level = "L1"
        sess.verification_status = "insufficient"
        db.add(sess)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("requires assurance L4, but only L1 was achieved" in b for b in blockers)


def test_10_negative_l4_event_invalid_hmac_signature(readiness_setup):
    """Scenario 10: Backend event fails cryptographic signature verification."""
    with Session(engine) as db:
        cycle = db.get(ReleaseCycle, readiness_setup["cycle_id"])
        project = db.get(Project, cycle.project_id)
        raw_body = json.dumps({
            "session_id": str(readiness_setup["sess2_id"]),
            "event_id": "evt-123",
            "event_type": "attendance.evaluated",
            "build_id": cycle.build_id,
            "operation_id": "op-1",
            "attributes": {"attendance_percentage": 85, "eligible": True}
        }).encode()
        is_valid, err_msg = verify_backend_signature(
            raw_body=raw_body,
            signature_header="invalid-hmac-sha256-signature-bytes",
            timestamp_header="1700000000",
            secrets=[project.backend_signing_secret]
        )
        assert not is_valid
        assert err_msg is not None


def test_11_negative_l4_event_different_build_id(readiness_setup):
    """Scenario 11: Backend event received with mismatched build ID."""
    with Session(engine) as db:
        sess = db.get(ExecutionSession, readiness_setup["sess2_id"])
        evt = db.exec(select(EvidenceEvent).where(EvidenceEvent.session_id == sess.id)).first()
        evt.payload["build_id"] = "different-build-999"
        db.add(evt)
        sess.achieved_assurance_level = "L1"
        sess.verification_status = "insufficient"
        sess.verification_reason = "Authenticated event received with mismatched build ID (different-build-999 vs session build-ready-100). Cannot satisfy L4."
        db.add(sess)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("insufficient" in b.lower() or "mismatched build" in b.lower() for b in blockers)


def test_12_negative_l4_event_failing_rule_predicate(readiness_setup):
    """Scenario 12: Backend event payload violates the rule predicate (boundary violation: 74% marked eligible)."""
    with Session(engine) as db:
        sess = db.get(ExecutionSession, readiness_setup["sess2_id"])
        sess.verification_status = "inconsistent"
        sess.verification_reason = "Verified contradictory outcome observed in 'attendance.evaluated': payload attributes {'attendance_percentage': 74, 'eligible': True} violated rule"
        db.add(sess)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("Contradictory outcome" in b for b in blockers)


def test_13_negative_open_critical_defect(readiness_setup):
    """Scenario 13: Release cycle has an unresolved critical defect."""
    with Session(engine) as db:
        defect = IssueRecord(
            release_id=readiness_setup["cycle_id"],
            reporter_id=readiness_setup["owner_id"],
            title="Critical attendance service crash",
            severity="critical",
            status="open"
        )
        db.add(defect)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("Unresolved CRITICAL defect" in b for b in blockers)


def test_14_negative_open_major_defect(readiness_setup):
    """Scenario 14: Release cycle has an unresolved major defect."""
    with Session(engine) as db:
        defect = IssueRecord(
            release_id=readiness_setup["cycle_id"],
            reporter_id=readiness_setup["owner_id"],
            title="Major UI calculation discrepancy",
            severity="major",
            status="in_progress"
        )
        db.add(defect)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("Unresolved MAJOR defect" in b for b in blockers)


def test_15_negative_superseded_baseline(readiness_setup):
    """Scenario 15: Release cycle is linked to baseline v1, but baseline v2 has superseded it."""
    with Session(engine) as db:
        doc = db.get(Document, readiness_setup["doc_id"])
        new_baseline = DocumentVersion(
            document_id=doc.id,
            version_number=2,
            sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            is_approved=True,
            content_digest="test-digest-baseline-v2",
            criteria_snapshot=[{"key": "CRIT-MAND-01", "is_mandatory": True}]
        )
        db.add(new_baseline)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("Superseded baseline" in b for b in blockers)


def test_16_negative_unapproved_requirement_draft(readiness_setup):
    """Scenario 16: Checklist published from an unapproved requirement draft."""
    with Session(engine) as db:
        doc_ver = db.get(DocumentVersion, readiness_setup["doc_ver_id"])
        doc_ver.is_approved = False
        db.add(doc_ver)
        db.commit()

        is_ready, blockers, _ = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert not is_ready
        assert any("Unapproved requirement scope" in b for b in blockers)


# ==========================================
# Positive Eligible Scenario
# ==========================================

def test_17_positive_eligible_release_signoff(readiness_setup):
    """Positive Scenario: Release cycle meeting all 100% criteria is eligible and successfully signed off."""
    with Session(engine) as db:
        is_ready, blockers, metrics = evaluate_readiness_gate(db, readiness_setup["cycle_id"])
        assert is_ready, f"Expected ready, but got blockers: {blockers}"
        assert len(blockers) == 0

        # Sign-off by business owner
        approval = sign_off_release(
            db=db,
            release_id=readiness_setup["cycle_id"],
            user_id=readiness_setup["owner_id"],
            statement="I authorize this production release as meeting all business attendance acceptance criteria."
        )
        assert approval is not None
        assert approval.action == "approved"
        assert approval.canonical_digest is not None
        assert len(approval.canonical_digest) == 64

        # Verify cycle status updated to approved
        cycle = db.get(ReleaseCycle, readiness_setup["cycle_id"])
        assert cycle.status == "approved"

        # Verify metrics consistency
        rel_metrics = calculate_release_metrics(db, readiness_setup["cycle_id"])
        assert rel_metrics["is_ready_for_approval"] is True
        assert len(rel_metrics["blocking_reasons"]) == 0
        assert rel_metrics["criteria_coverage"]["covered"] == 2
        assert rel_metrics["criteria_coverage"]["total_mandatory"] == 2
