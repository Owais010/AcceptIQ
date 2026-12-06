"""RELEASE-001 regressions: Mandatory ambiguity resolution workflow and BR-04 reproduction."""
import hashlib
import json
import uuid

from sqlmodel import Session, select

from app.core.db import engine
from app.modules.organizations.models import AuditEvent, ProjectRole
from app.modules.requirements.models import AcceptanceCriterion, Document, DocumentVersion
from tests.conftest import sign_in


BR04_ORIGINAL_TEXT = (
    "International meal allowances may be adjusted reasonably depending on "
    "destination tier and managerial discretion."
)
BR04_MISSING_DETAILS = (
    "The requirement lacks specific definitions for 'destination tier', "
    "the logic for 'reasonable' adjustments, and how 'managerial discretion' "
    "should be captured or enforced in the system."
)


def _setup_doc_with_br04(client, identities):
    sign_in(client, identities, "admin")
    with Session(engine) as db:
        db.add(
            ProjectRole(
                project_id=uuid.UUID(identities["project"]),
                user_id=uuid.UUID(identities["admin"]["id"]),
                role="ba",
            )
        )
        db.commit()

    base = f"/api/v1/projects/{identities['project']}"
    doc_resp = client.post(
        f"{base}/documents/upload",
        files={
            "file": (
                "expense_policy_v1.md",
                f"# Policy\n\n### BR-04 International Per-Diem Handling (Mandatory)\n{BR04_ORIGINAL_TEXT}\n".encode(),
                "text/markdown",
            )
        },
    )
    assert doc_resp.status_code == 201, doc_resp.text
    doc = doc_resp.json()

    with Session(engine) as db:
        br04 = AcceptanceCriterion(
            document_id=uuid.UUID(doc["id"]),
            project_id=uuid.UUID(identities["project"]),
            key="BR-04",
            title="International Per-Diem Handling",
            criterion_text=BR04_ORIGINAL_TEXT,
            source_location="BR-04 International Per-Diem Handling (Mandatory)",
            source_excerpt=BR04_ORIGINAL_TEXT,
            is_mandatory=True,
            ambiguity="ambiguous",
            missing_details=BR04_MISSING_DETAILS,
            status="draft",
        )
        br01 = AcceptanceCriterion(
            document_id=uuid.UUID(doc["id"]),
            project_id=uuid.UUID(identities["project"]),
            key="BR-01",
            title="Domestic Meal Limit",
            criterion_text="Domestic meals MUST be capped at INR 1,500 per calendar day.",
            source_location="BR-01",
            source_excerpt="Domestic meals MUST be capped at INR 1,500 per calendar day.",
            is_mandatory=True,
            ambiguity="clear",
            missing_details=None,
            status="approved",
        )
        db.add_all([br04, br01])
        db.commit()
        db.refresh(br04)
        db.refresh(br01)
        return base, doc["id"], str(br04.id), str(br01.id)


def test_release_001_br04_cannot_be_cleared_without_substantive_clarification(client, identities):
    base, doc_id, br04_id, _ = _setup_doc_with_br04(client, identities)

    # 1. Dropdown toggle alone MUST fail closed (422)
    r1 = client.put(f"{base}/criteria/{br04_id}", json={"ambiguity": "clear", "status": "approved"})
    assert r1.status_code == 422, r1.text

    # 2. Generic review note WITHOUT updating vague criterion_text / missing_details MUST fail closed (422)
    r2 = client.put(
        f"{base}/criteria/{br04_id}",
        json={
            "ambiguity": "clear",
            "status": "approved",
            "review_note": "BA verified verbatim policy threshold in customer UAT sandbox.",
        },
    )
    assert r2.status_code == 422, r2.text

    # 3. Updating criterion_text with text that STILL leaves unresolved ambiguity ("reasonably") MUST fail (422)
    r3 = client.put(
        f"{base}/criteria/{br04_id}",
        json={
            "ambiguity": "clear",
            "status": "approved",
            "criterion_text": "International meal allowances should be adjusted reasonably per tier.",
            "missing_details": "Cleared",
            "review_note": "Attempted trivial wording tweak still containing unresolved subjective terms.",
        },
    )
    assert r3.status_code == 422, r3.text

    # Baseline approval MUST remain blocked (400)
    assert client.post(f"{base}/documents/{doc_id}/approve").status_code == 400

    # 4. Synthetic stakeholder clarification: concrete limits, resolved missing_details, preserved source_excerpt
    clarified_text = (
        "International meal reimbursement is capped strictly at INR 2,500/day for Tier-A "
        "destinations and INR 1,800/day for Tier-B destinations; excess claims require written VP Finance approval."
    )
    r_ok = client.put(
        f"{base}/criteria/{br04_id}",
        json={
            "ambiguity": "clear",
            "status": "approved",
            "criterion_text": clarified_text,
            "missing_details": "Clarified with Finance Director (Synthetic Policy Memo #TP-04): Tier-A=2500, Tier-B=1800.",
            "review_note": "Stakeholder clarified concrete Tier-A/Tier-B daily reimbursement caps and exception path.",
            "resolution_disposition": "clarified",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    updated = r_ok.json()
    assert updated["criterion_text"] == clarified_text
    assert updated["source_excerpt"] == BR04_ORIGINAL_TEXT  # Original source quote preserved verbatim
    assert updated["ambiguity"] == "clear"
    assert updated["status"] == "approved"
    assert updated["reviewed_by"] == identities["admin"]["id"]

    # 5. Approve baseline and verify content_digest commits clarified content
    app_resp = client.post(f"{base}/documents/{doc_id}/approve")
    assert app_resp.status_code == 200, app_resp.text
    ver = app_resp.json()
    snap = ver["criteria_snapshot"]
    expected_digest = hashlib.sha256(
        json.dumps(snap, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    assert ver["content_digest"] == expected_digest
    br04_snap = next(c for c in snap if c["key"] == "BR-04")
    assert br04_snap["criterion_text"] == clarified_text
    assert br04_snap["source_excerpt"] == BR04_ORIGINAL_TEXT

    # Verify clarification audit trail & reviewer identity persisted
    with Session(engine) as db:
        events = db.exec(select(AuditEvent).where(AuditEvent.object_id == br04_id)).all()
        accepted = [e for e in events if e.action == "criterion_reviewed" and e.details.get("result") == "accepted"]
        rejected = [e for e in events if e.action == "criterion_review_rejected"]
        assert len(rejected) >= 3
        assert len(accepted) == 1
        assert str(accepted[0].actor_id) == identities["admin"]["id"]
        assert accepted[0].details["before"]["criterion_text"] == BR04_ORIGINAL_TEXT
        assert accepted[0].details["after"]["criterion_text"] == clarified_text
        assert accepted[0].details["resolution_disposition"] == "clarified"

        # Verify creating a draft revision preserves locked v1 historical snapshot untouched
        rev_resp = client.post(f"{base}/documents/{doc_id}/revisions")
        assert rev_resp.status_code == 201
        hist = db.exec(select(DocumentVersion).where(DocumentVersion.document_id == uuid.UUID(doc_id))).all()
        assert len(hist) == 1
        assert hist[0].content_digest == expected_digest


def test_release_001_authorized_exception_requires_rationale_and_audits(client, identities):
    base, doc_id, br04_id, _ = _setup_doc_with_br04(client, identities)

    # Short rationale rejected even with authorized_exception disposition
    bad = client.put(
        f"{base}/criteria/{br04_id}",
        json={
            "ambiguity": "clear",
            "status": "approved",
            "resolution_disposition": "authorized_exception",
            "review_note": "ok approved",
        },
    )
    assert bad.status_code == 422

    # Substantive explicit disposition rationale (>= 20 chars) accepted & audited
    good = client.put(
        f"{base}/criteria/{br04_id}",
        json={
            "ambiguity": "clear",
            "status": "approved",
            "resolution_disposition": "authorized_exception",
            "review_note": "Finance Sponsor authorized exception: existing manual VP override workflow governs tiers in Q1.",
        },
    )
    assert good.status_code == 200, good.text
    assert good.json()["source_excerpt"] == BR04_ORIGINAL_TEXT
    assert client.post(f"{base}/documents/{doc_id}/approve").status_code == 200
