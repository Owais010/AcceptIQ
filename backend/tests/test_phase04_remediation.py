"""AcceptIQ Phase 4 Remediation: NEW-003, NEW-005, NEW-006 Verification."""
import uuid
import pytest
from sqlmodel import Session, select
from app.core.db import engine
from app.core.security import get_password_hash
from app.models import User
from app.modules.organizations.models import Project, ProjectRole, Organization, Membership
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.evidence.models import ExecutionSession, EvidenceEvent
from app.modules.issues.models import IssueRecord
from app.modules.signoff.engine import evaluate_readiness_gate
from app.modules.evidence.engine import evaluate_predicate_string
from tests.conftest import sign_in
from tests.test_phase02_requirements import requirement
from tests.test_phase02_rules import rule_case, ATTENDANCE_RULE
from tests.test_phase03_tester_workspace import workspace_setup

AC05_PREDICATE = "(subtotal_minor > 100000 AND delivery_fee_minor == 0) OR (subtotal_minor <= 100000 AND delivery_fee_minor == 8000)"

def test_new05_delivery_fee_boundary_exact_paise():
    """NEW-005: Exact numerical boundary verification for delivery fee rule at 999, 1000, and 1001."""
    # 1. Cart subtotal = INR 999.00 (99900 paise) <= 100000 -> Standard Fee INR 80 (8000 paise)
    assert evaluate_predicate_string(AC05_PREDICATE, {"subtotal_minor": 99900, "delivery_fee_minor": 8000}) is True
    # Defect: free delivery given prematurely on 999
    assert evaluate_predicate_string(AC05_PREDICATE, {"subtotal_minor": 99900, "delivery_fee_minor": 0}) is False

    # 2. Cart subtotal = INR 1,000.00 (100000 paise) <= 100000 -> Standard Fee INR 80 (8000 paise)
    assert evaluate_predicate_string(AC05_PREDICATE, {"subtotal_minor": 100000, "delivery_fee_minor": 8000}) is True
    # Defect: free delivery given on exactly 1000
    assert evaluate_predicate_string(AC05_PREDICATE, {"subtotal_minor": 100000, "delivery_fee_minor": 0}) is False

    # 3. Cart subtotal = INR 1,001.00 (100100 paise) > 100000 -> FREE Delivery (0 paise)
    assert evaluate_predicate_string(AC05_PREDICATE, {"subtotal_minor": 100100, "delivery_fee_minor": 0}) is True
    # Defect: fee charged on 1001 (Build v1.0.0 defect)
    assert evaluate_predicate_string(AC05_PREDICATE, {"subtotal_minor": 100100, "delivery_fee_minor": 8000}) is False


def test_new06_cross_release_defect_blocking_and_retest_reconciliation(client, identities, workspace_setup):
    """NEW-006: Open defects on prior releases block newer releases until reconciled with retest evidence."""
    pid = workspace_setup["project_id"]
    r1_id = workspace_setup["release_id"]
    item_id = workspace_setup["item_id"]
    aid = workspace_setup["assignment_id"]

    # 1. Publish checklist for Release v1.0.0 and report defect
    from app.modules.releases.governance import rule_digest
    from app.modules.evidence.models import utc_now
    with Session(engine) as db:
        version = db.exec(select(ChecklistVersion).where(ChecklistVersion.release_id == r1_id)).first()
        items = db.exec(select(ChecklistItem).where(ChecklistItem.checklist_version_id == version.id)).all()
        for it in items:
            rule = dict(it.verification_rule or {})
            rule["review_status"] = "approved"
            rule["activated"] = True
            rule["reviewed_by"] = identities["admin"]["id"]
            rule["review_digest"] = rule_digest(it)
            it.verification_rule = rule
            db.add(it)
        version.is_published = True
        version.published_by = uuid.UUID(identities["admin"]["id"])
        version.published_at = utc_now()
        db.add(version)
        db.commit()

    sign_in(client, identities, 'tester')
    start_res = client.post(f"/api/v1/assignments/{aid}/sessions/start")
    s1_id = start_res.json()["session"]["id"]

    fail_res = client.post(f"/api/v1/assignments/{aid}/report-failure", json={
        "session_id": s1_id,
        "title": "Delivery fee charged on cart exceeding INR 1000",
        "description": "Expected free delivery, charged 8000 paise.",
        "repro_steps": "1. Add item 100100 paise\n2. View cart\n3. Observed delivery_fee_minor = 8000",
        "severity": "critical"
    })
    assert fail_res.status_code == 200
    issue_id = fail_res.json()["issue"]["id"]

    # Release v1 is blocked
    with Session(engine) as db:
        r1_ready, r1_blockers, _ = evaluate_readiness_gate(db, r1_id)
        print("DEBUG r1_blockers:", r1_blockers)
        assert r1_ready is False
        assert any("Unresolved CRITICAL defect" in b for b in r1_blockers)

    # 2. Register Release v2.0.0 on same project and publish checklist
    sign_in(client, identities, 'admin')
    reg_v2 = client.post(f"/api/v1/projects/{pid}/releases/register", json={
        "build_id": "v2.0.0",
        "environment": "staging",
        "commit_sha": "a1b2c3d4e5"
    })
    assert reg_v2.status_code == 201
    r2_id = uuid.UUID(reg_v2.json()["id"])

    # Review all rules & publish checklist on v2
    cl_res = client.get(f"/api/v1/releases/{r2_id}/checklist")
    r2_items = cl_res.json()["items"]
    for it in r2_items:
        assert client.put(f"/api/v1/releases/{r2_id}/checklist/items/{it['id']}/rule", json={
            "expected_digest": it["review_digest"], "rule": ATTENDANCE_RULE}).status_code == 200
        it = next(row for row in client.get(f"/api/v1/releases/{r2_id}/checklist").json()["items"] if row["id"] == it["id"])
        client.post(f"/api/v1/releases/{r2_id}/checklist/items/{it['id']}/activate-rule", json={
            "decision": "approved",
            "expected_digest": it["review_digest"],
            "confirm_instrumentation": True,
            "note": "Rule approved for v2"
        })
    pub2 = client.post(f"/api/v1/releases/{r2_id}/checklist/publish")
    assert pub2.status_code == 200

    # Assign and pass all scenarios on v2.0.0
    v2_assignments = []
    for it in r2_items:
        asgn_res = client.post(f"/api/v1/releases/{r2_id}/assignments", json={
            "item_id": it["id"],
            "tester_id": identities["tester"]["id"],
            "is_required": True
        })
        v2_assignments.append(asgn_res.json()["id"])

    v2_aid = v2_assignments[0]

    # Start session on v2 for primary item and verify
    sign_in(client, identities, 'tester')
    v2_start = client.post(f"/api/v1/assignments/{v2_aid}/sessions/start")
    v2_sid = v2_start.json()["session"]["id"]
    client.post(f"/api/v1/sessions/{v2_sid}/consent", json={"consent": True})

    resolution = {"status": "resolved", "retest_assignment_id": v2_aid, "retest_session_id": v2_sid,
                  "retest_notes": "The corrected build verified eligibility at the attendance threshold."}
    sign_in(client, identities, 'owner')
    assert client.get(f"/api/v1/issues/{issue_id}/retest-options").json() == []
    assert client.patch(f"/api/v1/issues/{issue_id}", json={"status":"resolved"}).status_code == 422
    assert client.patch(f"/api/v1/issues/{issue_id}", json=resolution).status_code == 422
    assert client.get(f"/api/v1/issues/{issue_id}").json()["status"] not in ("closed","resolved")
    # Ingest a synthetic trusted outcome through the service and submit through the tester route.
    from app.modules.evidence.service import ingest_authenticated_backend_event
    with Session(engine) as db:
        ingest_authenticated_backend_event(db, uuid.UUID(v2_sid), uuid.uuid4().hex,
            ATTENDANCE_RULE["trusted_event"], "v2.0.0", uuid.uuid4().hex, {"attendance_percentage":75,"eligible":True})
    sign_in(client, identities, 'tester')
    submitted = client.post(f"/api/v1/sessions/{v2_sid}/submit", json={"tester_attestation":"passed"})
    assert submitted.json()["verification_status"] == "verified", submitted.text

    # CRITICAL CHECK: Release v2 is STILL blocked because historical defect on v1 remains unresolved!
    with Session(engine) as db:
        r2_ready, r2_blockers, _ = evaluate_readiness_gate(db, r2_id)
        assert r2_ready is False
        assert any("Unresolved CRITICAL defect" in b for b in r2_blockers)

    # 3. Reconcile defect with verified retest evidence from v2
    assert client.patch(f"/api/v1/issues/{issue_id}", json=resolution).status_code == 403
    sign_in(client, identities, 'owner')
    choices = client.get(f"/api/v1/issues/{issue_id}/retest-options")
    assert choices.status_code == 200, choices.text
    assert [(r['session_id'], r['assignment_id']) for r in choices.json()] == [(v2_sid, v2_aid)]
    reconcile_res = client.patch(f"/api/v1/issues/{issue_id}", json=resolution)
    assert reconcile_res.status_code == 200
    updated_issue = reconcile_res.json()
    assert updated_issue["status"] == "resolved"
    assert updated_issue["sync_metadata"]["retest"]["retest_session_id"] == v2_sid

    # Now Release v2 gate is READY for human business sign-off!
    with Session(engine) as db:
        r2_ready_after, r2_blockers_after, _ = evaluate_readiness_gate(db, r2_id)
        assert r2_ready_after is True
        assert len(r2_blockers_after) == 0

    # 4. Retest failure / Reopening defect: If defect is reopened, Release v2 is immediately blocked again!
    reopen_res = client.patch(f"/api/v1/issues/{issue_id}", json={"status": "open"})
    assert reopen_res.status_code == 200
    with Session(engine) as db:
        r2_reopened_ready, r2_reopened_blockers, _ = evaluate_readiness_gate(db, r2_id)
        assert r2_reopened_ready is False
        assert any("Unresolved CRITICAL defect" in b for b in r2_reopened_blockers)


def test_new03_role_restrictions(client, identities, workspace_setup):
    """NEW-003: Pure tester user can execute tests but is strictly prohibited from admin/owner operations."""
    pid = workspace_setup["project_id"]
    rid = workspace_setup["release_id"]
    aid = workspace_setup["assignment_id"]

    sign_in(client, identities, 'tester')

    # Allowed: view workspace
    ws_res = client.get(f"/api/v1/assignments/{aid}/workspace")
    assert ws_res.status_code == 200

    # Prohibited: Approve / Sign-Off release (Owner-only)
    signoff_res = client.post(f"/api/v1/releases/{rid}/sign-off", json={
        "statement": "I hereby authorize and approve this release cycle."
    })
    assert signoff_res.status_code == 403

    # Prohibited: Publish checklist (BA/PM only)
    pub_res = client.post(f"/api/v1/releases/{rid}/checklist/publish")
    assert pub_res.status_code == 403

    # Prohibited: Mutate project roles (Admin only)
    role_res = client.put(f"/api/v1/projects/{pid}/roles", json={
        "user_id": identities["observer"]["id"],
        "roles": ["owner"]
    })
    assert role_res.status_code == 403


def test_func002_003_ai_authorization_and_governance(client, identities, workspace_setup):
    """FUNC-002 & FUNC-003: AI authorization governance, role checks, and extraction guard."""
    pid = workspace_setup["project_id"]

    # 1. Tester cannot authorize AI processing
    sign_in(client, identities, "tester")
    auth_res = client.post(f"/api/v1/projects/{pid}/authorize-ai", json={"authorized": True})
    assert auth_res.status_code == 403

    # 2. PM/Admin can authorize AI processing
    sign_in(client, identities, "admin")
    auth_res = client.post(f"/api/v1/projects/{pid}/authorize-ai", json={"authorized": True})
    assert auth_res.status_code == 200
    assert auth_res.json()["ai_processing_authorized"] is True

    # 3. Quota/Status endpoint reflects authorized state
    status_res = client.get(f"/api/v1/projects/{pid}/ai-quota")
    assert status_res.status_code == 200
    assert status_res.json()["project_ai_authorized"] is True

    # 4. Revocation works and persists
    revoke_res = client.post(f"/api/v1/projects/{pid}/authorize-ai", json={"authorized": False})
    assert revoke_res.status_code == 200
    assert revoke_res.json()["ai_processing_authorized"] is False

    status_res = client.get(f"/api/v1/projects/{pid}/ai-quota")
    assert status_res.json()["project_ai_authorized"] is False


def test_func011_012_audit_trail_and_jira_integration(client, identities, workspace_setup):
    """FUNC-011 & FUNC-012: Comprehensive activity trail and Jira integration runtime status."""
    org_id = identities["org"]

    # 1. Admin can access integrations status
    sign_in(client, identities, "admin")
    integ_res = client.get("/api/v1/integrations/status")
    assert integ_res.status_code == 200
    integ_data = integ_res.json()
    assert "jira" in integ_data
    assert "cloudflare_ai" in integ_data
    assert integ_data["jira"]["status"] in ("Configured", "Sandbox", "Healthy", "Degraded", "Unconfigured", "sandbox_mode")

    # 2. Activity Center queries organization audit events
    act_res = client.get(f"/api/v1/organizations/{org_id}/activity")
    assert act_res.status_code == 200
    activities = act_res.json()
    assert isinstance(activities, list)
    assert len(activities) > 0
    first_act = activities[0]
    assert "action" in first_act or "label" in first_act
    assert "created_at" in first_act


def test_new08_qa_secret_eliminated():
    """NEW-008: Verify no distributable report, spec, or artifact contains the deprecated QA secret."""
    import os
    leaked_needle = "".join(["e4a19c72d8e0349b", "81f15306d15fca78", "326a570bd96f7c68", "b6c41b80d0d82914"])
    scan_roots = [
        "complete test/phase-04-ai-integrations-audit/reports",
        "complete test/phase-04-ai-integrations-audit/specs",
        "complete test/phase-03-tester-evidence",
        "backend",
        "frontend/src",
        "scripts"
    ]
    for r in scan_roots:
        if os.path.exists(r):
            for root, _, files in os.walk(r):
                for f in files:
                    if f.endswith((".md", ".json", ".cjs", ".ts", ".tsx", ".py")):
                        p = os.path.join(root, f)
                        if "test_phase04_remediation.py" in p:
                            continue
                        content = open(p, "r", encoding="utf-8", errors="ignore").read()
                        assert leaked_needle not in content, f"Leaked QA secret found in distributable file: {p}"


def test_new09_ambiguity_notice_preservation_and_classification():
    """NEW-009: Verify explicit source ambiguity notices are preserved across all 6 domain BRDs."""
    from app.modules.requirements.ai import extract_arbitrary_brd_nlp
    import glob

    fixtures = sorted(glob.glob("fixtures/domain_brds/*.md"))
    assert len(fixtures) == 6, f"Expected 6 enterprise domain fixtures, found {len(fixtures)}"

    for fpath in fixtures:
        text = open(fpath, "r", encoding="utf-8").read()
        criteria = extract_arbitrary_brd_nlp(text)
        assert len(criteria) >= 4, f"Expected at least 4 criteria for {fpath}"

        # The 4th item in each BRD has an explicit Ambiguity Notice
        ambiguous_items = [c for c in criteria if c.ambiguity == "ambiguous"]
        assert len(ambiguous_items) >= 1, f"Expected ambiguous criteria in {fpath}"
        assert any("Source ambiguity notice:" in (c.missing_details or "") for c in ambiguous_items), (
            f"Expected preserved source ambiguity notice in {fpath}"
        )


def test_new10_contradictory_boundary_condition_detection():
    """NEW-010: Verify detection of contradictory boundary conditions (e.g. EduTrack 89.499% rounding rule)."""
    from app.modules.requirements.ai import extract_arbitrary_brd_nlp, evaluate_ambiguity_and_contradiction

    # 1. EduTrack BR-EDU-02 contains rounding rule that produces 89.50% ('A') but boundary assigns 'B+'
    edu_text = open("fixtures/domain_brds/01_education_brd.md", "r", encoding="utf-8").read()
    criteria = extract_arbitrary_brd_nlp(edu_text)
    edu_02 = next((c for c in criteria if c.key == "BR-EDU-02"), None)
    assert edu_02 is not None
    assert edu_02.ambiguity == "contradictory"
    assert "89.499%" in edu_02.missing_details
    assert "pre- or post-boundary" in edu_02.missing_details

    # 2. General contradictory obligation and prohibition
    amb, details = evaluate_ambiguity_and_contradiction(
        "Conflicting Rule",
        "The system must simultaneously permit user login but cannot allow user authentication."
    )
    assert amb == "contradictory"


def test_new11_integration_runtime_verification_transparency(client, identities):
    """NEW-011: Verify integrations transparently report NOT_VERIFIED for unconfigured external services."""
    sign_in(client, identities, "admin")
    res = client.get("/api/v1/integrations/status")
    assert res.status_code == 200
    data = res.json()

    # External Jira Cloud sync transparency
    assert "jira" in data
    assert "NOT_VERIFIED" in data["jira"]["verification_status"]
    assert data["jira"]["live_sync_verified"] is False

    # External SMTP email delivery transparency
    assert "email_service" in data
    assert "NOT_VERIFIED" in data["email_service"]["verification_status"]
    assert data["email_service"]["external_delivery_verified"] is False
    assert data["email_service"]["outbox_queue_operational"] is True


def test_new12_async_ai_extraction_status_and_quota_transparency(client, identities, workspace_setup):
    """NEW-012: Verify asynchronous extraction enqueuing, progress reporting, and status tracking."""
    pid = workspace_setup["project_id"]

    # Create editable document
    sign_in(client, identities, "admin")
    doc_res = client.post(f"/api/v1/projects/{pid}/documents/upload", files={
        "file": ("Async_BRD.md", b"# Simple BRD\n### BR-01: Login\nMust log in.", "text/markdown")
    })
    assert doc_res.status_code == 201
    doc_id = doc_res.json()["id"]

    # 1. Enqueue async extraction
    async_res = client.post(f"/api/v1/projects/{pid}/documents/{doc_id}/extract-async?mode=heuristic")
    assert async_res.status_code == 202
    job_id = async_res.json()["job_id"]
    assert async_res.json()["status"] == "queued"

    # 2. Query status endpoint
    status_res = client.get(f"/api/v1/projects/{pid}/documents/{doc_id}/extraction-status/{job_id}")
    assert status_res.status_code == 200
    status_data = status_res.json()
    assert status_data["job_id"] == job_id
    assert status_data["status"] in ("queued", "running", "succeeded")
    assert "progress_info" in status_data
    assert "quota_exhausted" in status_data
    assert "can_retry" in status_data
    assert status_data["mode"] == "heuristic"


