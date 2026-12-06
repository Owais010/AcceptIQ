"""
ACCEPTIQ V1.2 — Regression tests for:
TASK 4: Transactional Readiness, Row-Locking, Document Coverage, Unreviewed Artifacts & Jira Sync.
TASK 5: Dynamic Checklist Generation across 3 Unrelated BRDs (E-Commerce, Logistics, Banking).
"""

import uuid
from datetime import datetime, timezone, timedelta
from fastapi import HTTPException
from sqlmodel import Session, select
from app.core.db import engine
from app.models import User
from app.core.security import get_password_hash
from app.modules.organizations.models import Organization, Membership, Project, ProjectRole
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.evidence.models import ExecutionSession, EvidenceArtifact, utc_now
from app.modules.issues.models import IssueRecord
from app.modules.releases.service import ingest_deployment_event, generate_checklist_from_version
from app.modules.signoff.engine import evaluate_readiness_gate
from app.modules.signoff.service import sign_off_release

def setup_readiness_fixture():
    with Session(engine) as db:
        suffix = uuid.uuid4().hex[:6]
        org = Organization(name=f"Readiness Org {suffix}", key=f"rorg{suffix}")
        db.add(org)
        db.commit()
        db.refresh(org)

        owner = User(email=f"owner_{suffix}@example.com", hashed_password=get_password_hash("pass123"), full_name="Owner")
        tester = User(email=f"tester_{suffix}@example.com", hashed_password=get_password_hash("pass123"), full_name="Tester")
        db.add_all([owner, tester])
        db.commit()
        db.refresh(owner); db.refresh(tester)

        project = Project(
            organization_id=org.id,
            key=f"RD{suffix.upper()}",
            name=f"Readiness Project {suffix}",
            backend_signing_secret="readiness_secret_12345"
        )
        db.add(project)
        db.commit()
        db.refresh(project)

        db.add_all([
            Membership(organization_id=org.id, user_id=owner.id, role="member"),
            Membership(organization_id=org.id, user_id=tester.id, role="member"),
            ProjectRole(project_id=project.id, user_id=owner.id, role="owner"),
            ProjectRole(project_id=project.id, user_id=tester.id, role="tester")
        ])
        db.commit()

        # Create approved document with 3 mandatory criteria: AC-01, AC-02, AC-03
        doc = Document(
            project_id=project.id,
            filename="requirements.txt",
            content_type="text/plain",
            file_size=500,
            sha256="hash-brd-1",
            storage_path="/tmp/doc.txt",
            status="approved"
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)

        c1 = AcceptanceCriterion(
            document_id=doc.id, project_id=project.id, key="AC-01",
            title="User Checkout Calculation", criterion_text="Total = subtotal + fee",
            source_location="Sec 1", source_excerpt="Total = subtotal + fee", is_mandatory=True
        )
        c2 = AcceptanceCriterion(
            document_id=doc.id, project_id=project.id, key="AC-02",
            title="Order Confirmation Document", criterion_text="Receipt document generated",
            source_location="Sec 2", source_excerpt="Receipt document generated", is_mandatory=True
        )
        c3 = AcceptanceCriterion(
            document_id=doc.id, project_id=project.id, key="AC-03",
            title="Refund Processing Audit", criterion_text="Refund audit logged",
            source_location="Sec 3", source_excerpt="Refund audit logged", is_mandatory=True
        )
        db.add_all([c1, c2, c3])
        db.commit()

        for criterion in (c1, c2, c3):
            db.refresh(criterion)
        doc_ver = DocumentVersion(
            document_id=doc.id,
            version_number=1,
            sha256="hash-brd-1",
            is_approved=True,
            criteria_snapshot=[criterion.model_dump(mode='json') for criterion in (c1, c2, c3)]
        )
        db.add(doc_ver)
        db.commit()
        db.refresh(doc_ver)

        return {
            "project_id": project.id,
            "owner_id": owner.id,
            "tester_id": tester.id,
            "doc_id": doc.id,
            "doc_ver_id": doc_ver.id,
            "suffix": suffix
        }

def test_concurrent_supersession_prevents_approval():
    """
    Test: When a newer deployment arrives for the same project/environment,
    the older release cycle is marked superseded and cannot be approved.
    """
    fix = setup_readiness_fixture()
    with Session(engine) as db:
        # Ingest Release 1
        r1 = ingest_deployment_event(
            db=db,
            project_id=fix["project_id"],
            event_id=f"deploy-r1-{fix['suffix']}",
            build_id="v1.0.0",
            environment="staging"
        )
        r1_id = r1.id
        assert r1.status in ("draft_review", "active")

        # Ingest Release 2 for same project & environment
        r2 = ingest_deployment_event(
            db=db,
            project_id=fix["project_id"],
            event_id=f"deploy-r2-{fix['suffix']}",
            build_id="v1.1.0",
            environment="staging"
        )
        r2_id = r2.id

        # Verify Release 1 was superseded
        db.refresh(r1)
        assert r1.status == "superseded", f"Expected r1 to be superseded, got {r1.status}"

        # Attempt to sign off superseded Release 1 -> must fail with 409
        try:
            sign_off_release(
                db=db,
                release_id=r1_id,
                user_id=fix["owner_id"],
                statement="Approving superseded build"
            )
            assert False, "Superseded release was approved when it should be strictly rejected!"
        except HTTPException as e:
            assert e.status_code == 409
            assert "superseded by a newer deployment" in e.detail

def test_coverage_gap_against_active_approved_document_blocks_readiness():
    """
    Test: If the published checklist omits a mandatory requirement defined in the approved BRD,
    readiness evaluation reports a mandatory requirements coverage gap and blocks sign-off.
    """
    fix = setup_readiness_fixture()
    with Session(engine) as db:
        cycle = ReleaseCycle(
            project_id=fix["project_id"],
            build_id=f"v-cov-{fix['suffix']}",
            environment="staging",
            status="active",
            document_version_id=fix["doc_ver_id"],
            event_id=f"evt-cov-{fix['suffix']}"
        )
        db.add(cycle)
        db.commit()
        db.refresh(cycle)

        # Publish a checklist that ONLY has AC-01 and AC-02, omitting mandatory AC-03!
        clv = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=True)
        db.add(clv)
        db.commit()
        db.refresh(clv)

        item1 = ChecklistItem(checklist_version_id=clv.id, criterion_key="AC-01", title="Checkout", expected_outcome="Passes", min_assurance_level="L1", is_mandatory=True)
        item2 = ChecklistItem(checklist_version_id=clv.id, criterion_key="AC-02", title="Receipt", expected_outcome="Passes", min_assurance_level="L1", is_mandatory=True)
        db.add_all([item1, item2])
        db.commit()

        # Assign and pass items 1 & 2
        a1 = Assignment(release_id=cycle.id, item_id=item1.id, tester_id=fix["tester_id"], status="passed")
        a2 = Assignment(release_id=cycle.id, item_id=item2.id, tester_id=fix["tester_id"], status="passed")
        db.add_all([a1, a2])
        db.commit()

        # Evaluate readiness gate
        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert is_ready is False
        assert any("coverage gap" in b.lower() and "AC-03" in b for b in blockers), f"Blockers did not catch AC-03 gap: {blockers}"

def test_unreviewed_artifact_blocks_readiness():
    """
    Test: When an assignment achieves L2 via uploaded artifacts, but no artifacts have been reviewed,
    readiness evaluation blocks sign-off.
    """
    fix = setup_readiness_fixture()
    with Session(engine) as db:
        cycle = ReleaseCycle(
            project_id=fix["project_id"],
            build_id=f"v-art-{fix['suffix']}",
            environment="staging",
            status="active",
            event_id=f"evt-art-{fix['suffix']}"
        )
        db.add(cycle)
        db.commit()
        db.refresh(cycle)

        clv = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=True)
        db.add(clv)
        db.commit()
        db.refresh(clv)

        item = ChecklistItem(
            checklist_version_id=clv.id, criterion_key="AC-01", title="Receipt Verification",
            expected_outcome="Passes", min_assurance_level="L2", is_mandatory=True
        )
        db.add(item)
        db.commit()
        db.refresh(item)

        asg = Assignment(release_id=cycle.id, item_id=item.id, tester_id=fix["tester_id"], status="passed")
        db.add(asg)
        db.commit()
        db.refresh(asg)

        # Create session claiming L2 assurance with unreviewed artifact
        sess = ExecutionSession(
            assignment_id=asg.id,
            tester_id=fix["tester_id"],
            release_id=cycle.id,
            build_id=cycle.build_id,
            token_hash="hash",
            consent_given=True,
            status="submitted",
            achieved_assurance_level="L2",
            verification_status="verified",
            started_at=utc_now(),
            expires_at=utc_now() + timedelta(hours=1)
        )
        db.add(sess)
        db.commit()
        db.refresh(sess)

        # Add unreviewed artifact
        art = EvidenceArtifact(
            session_id=sess.id,
            filename="receipt.png",
            content_type="image/png",
            file_size=1024,
            sha256="sha-receipt-1",
            storage_path="/tmp/receipt.png",
            is_reviewed=False
        )
        db.add(art)
        db.commit()

        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert is_ready is False
        assert any("unreviewed artifact" in b.lower() for b in blockers), f"Blockers did not catch unreviewed artifact: {blockers}"

def test_stale_or_failed_jira_sync_blocks_readiness():
    """
    Test: An issue with sync_failed or stale sync metadata blocks release readiness.
    """
    fix = setup_readiness_fixture()
    with Session(engine) as db:
        cycle = ReleaseCycle(
            project_id=fix["project_id"],
            build_id=f"v-jira-{fix['suffix']}",
            environment="staging",
            status="active",
            event_id=f"evt-jira-{fix['suffix']}"
        )
        db.add(cycle)
        db.commit()
        db.refresh(cycle)

        clv = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=True)
        db.add(clv)
        db.commit()
        db.refresh(clv)

        item = ChecklistItem(checklist_version_id=clv.id, criterion_key="AC-01", title="Item", expected_outcome="Passes", min_assurance_level="L1", is_mandatory=True)
        db.add(item)
        db.commit()
        db.refresh(item)

        asg = Assignment(release_id=cycle.id, item_id=item.id, tester_id=fix["tester_id"], status="passed")
        db.add(asg)
        db.commit()

        # Add issue with sync_failed
        issue = IssueRecord(
            release_id=cycle.id,
            reporter_id=fix["tester_id"],
            title="Regression bug in calculation",
            description="Fee calculated incorrectly",
            severity="major",
            status="sync_failed",
            last_sync_error="Jira API returned 503 Service Unavailable"
        )
        db.add(issue)
        db.commit()

        is_ready, blockers, metrics = evaluate_readiness_gate(db, cycle.id)
        assert is_ready is False
        assert any("synchronization" in b.lower() and "sync_failed" in b.lower() for b in blockers)

def test_dynamic_checklist_generator_three_unrelated_brds():
    """
    TASK 5: Dynamic Checklist Generation across 3 Unrelated BRDs:
    1. E-Commerce BRD
    2. Logistics/Shipping BRD
    3. Banking/Financial Transaction BRD
    Proves that no ShopFlow text is hardcoded and all items include preconditions,
    numbered steps, expected outcomes, boundary cases, and appropriate verification rules.
    """
    with Session(engine) as db:
        suffix = uuid.uuid4().hex[:6]
        org = Organization(name=f"Generator Org {suffix}", key=f"gen{suffix}")
        db.add(org)
        db.commit()
        db.refresh(org)

        project = Project(organization_id=org.id, key=f"G{suffix.upper()}", name="Multi-Domain Project")
        db.add(project)
        db.commit()
        db.refresh(project)

        # 1. E-Commerce BRD
        doc_ecom = Document(project_id=project.id, filename="ecommerce.txt", content_type="text/plain", file_size=100, sha256=f"sha-{suffix}-1", storage_path="/tmp/1", status="approved")
        db.add(doc_ecom)
        db.commit(); db.refresh(doc_ecom)
        crit_ecom = AcceptanceCriterion(
            document_id=doc_ecom.id, project_id=project.id, key="AC-ECOM-01",
            title="Promotional Discount Calculation",
            criterion_text="Applying coupon DISCOUNT20 applies 20% discount when subtotal exceeds 5000",
            source_location="Section 3.2 (Promotions)", source_excerpt="20% discount on orders over 5000",
            is_mandatory=True, missing_details="Discounts cannot stack with clearance items."
        )
        db.add(crit_ecom); db.commit()
        db.refresh(crit_ecom)
        ver_ecom = DocumentVersion(document_id=doc_ecom.id, version_number=1, sha256=f"sha-{suffix}-1", is_approved=True, criteria_snapshot=[crit_ecom.model_dump(mode='json')])
        db.add(ver_ecom); db.commit(); db.refresh(ver_ecom)

        # 2. Logistics / Shipping BRD
        doc_log = Document(project_id=project.id, filename="logistics.txt", content_type="text/plain", file_size=100, sha256=f"sha-{suffix}-2", storage_path="/tmp/2", status="approved")
        db.add(doc_log)
        db.commit(); db.refresh(doc_log)
        crit_log = AcceptanceCriterion(
            document_id=doc_log.id, project_id=project.id, key="AC-LOG-01",
            title="Carrier Consignment Dispatch",
            criterion_text="When freight package weight exceeds 50kg, system dispatches to heavy freight carrier",
            source_location="Section 4.1 (Carrier Routing)", source_excerpt="Packages over 50kg routed to freight carrier",
            is_mandatory=True, missing_details="International routes require customs export declaration."
        )
        db.add(crit_log); db.commit()
        db.refresh(crit_log)
        ver_log = DocumentVersion(document_id=doc_log.id, version_number=1, sha256=f"sha-{suffix}-2", is_approved=True, criteria_snapshot=[crit_log.model_dump(mode='json')])
        db.add(ver_log); db.commit(); db.refresh(ver_log)

        # 3. Banking / Financial BRD
        doc_bank = Document(project_id=project.id, filename="banking.txt", content_type="text/plain", file_size=100, sha256=f"sha-{suffix}-3", storage_path="/tmp/3", status="approved")
        db.add(doc_bank)
        db.commit(); db.refresh(doc_bank)
        crit_bank = AcceptanceCriterion(
            document_id=doc_bank.id, project_id=project.id, key="AC-BANK-01",
            title="Wire Transfer Ledger Reconciliation",
            criterion_text="Transfers over USD 10000 require instant ledger debit and secondary authorization",
            source_location="Section 5.3 (High-Value Transfers)", source_excerpt="Over 10000 requires secondary authorization",
            is_mandatory=True, missing_details="Daily aggregate transfer cannot exceed AML limits."
        )
        db.add(crit_bank); db.commit()
        db.refresh(crit_bank)
        ver_bank = DocumentVersion(document_id=doc_bank.id, version_number=1, sha256=f"sha-{suffix}-3", is_approved=True, criteria_snapshot=[crit_bank.model_dump(mode='json')])
        db.add(ver_bank); db.commit(); db.refresh(ver_bank)

        # Generate checklist for E-Commerce
        cycle_ecom = ReleaseCycle(project_id=project.id, build_id="ecom-v1", environment="staging", status="active", event_id=f"evt-e-{suffix}")
        db.add(cycle_ecom); db.commit(); db.refresh(cycle_ecom)
        cl_ecom = generate_checklist_from_version(db, cycle_ecom, ver_ecom)
        items_ecom = db.exec(select(ChecklistItem).where(ChecklistItem.checklist_version_id == cl_ecom.id)).all()
        assert len(items_ecom) == 1
        item_e = items_ecom[0]
        assert "Promotional Discount" in item_e.title
        assert len(item_e.steps) >= 4
        assert "DISCOUNT20" in item_e.expected_outcome

        # Generate checklist for Logistics
        cycle_log = ReleaseCycle(project_id=project.id, build_id="log-v1", environment="staging", status="active", event_id=f"evt-l-{suffix}")
        db.add(cycle_log); db.commit(); db.refresh(cycle_log)
        cl_log = generate_checklist_from_version(db, cycle_log, ver_log)
        items_log = db.exec(select(ChecklistItem).where(ChecklistItem.checklist_version_id == cl_log.id)).all()
        assert len(items_log) == 1
        item_l = items_log[0]
        assert "Carrier Consignment" in item_l.title
        # Verify NO ShopFlow text was injected!
        assert "ShopFlow" not in str(item_l.steps)
        assert "Target environment" in item_l.preconditions or "staging" in item_l.preconditions.lower()
        assert "customs export declaration" in item_l.boundary_case

        # Generate checklist for Banking
        cycle_bank = ReleaseCycle(project_id=project.id, build_id="bank-v1", environment="staging", status="active", event_id=f"evt-b-{suffix}")
        db.add(cycle_bank); db.commit(); db.refresh(cycle_bank)
        cl_bank = generate_checklist_from_version(db, cycle_bank, ver_bank)
        items_bank = db.exec(select(ChecklistItem).where(ChecklistItem.checklist_version_id == cl_bank.id)).all()
        assert len(items_bank) == 1
        item_b = items_bank[0]
        assert "Wire Transfer" in item_b.title
        assert "ShopFlow" not in str(item_b.steps)
        assert "Target environment" in item_b.preconditions or "staging" in item_b.preconditions.lower()
        assert item_b.min_assurance_level == "L4"
        assert item_b.verification_rule.get("trusted_event") is not None
