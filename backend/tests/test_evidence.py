import io
from PIL import Image
import uuid
from datetime import datetime, timezone
import pytest
from sqlmodel import Session, select
from fastapi.testclient import TestClient
from fastapi import HTTPException

from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Organization, Project, ProjectRole, Membership
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact
from app.modules.evidence.service import (
    start_execution_session,
    set_session_consent,
    ingest_browser_events,
    ingest_authenticated_backend_event,
    save_artifact,
    submit_session_and_evaluate
)

@pytest.fixture
def test_setup():
    with Session(engine) as db:
        user = User(email="tester@shopflow.dev", hashed_password="pw", is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)

        org = Organization(name="ShopFlow Corp", slug="shopflow-corp", created_by_id=user.id)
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
        db.add(Membership(organization_id=org.id, user_id=user.id, active=True))
        db.add(ProjectRole(project_id=project.id, user_id=user.id, role='tester'))
        db.commit()

        cycle_v1 = ReleaseCycle(
            project_id=project.id,
            build_id="v1.0.0-build.101",
            commit_sha="abcd1234abcd",
            event_id="deploy-v1-001",
            status="active"
        )
        db.add(cycle_v1)

        cycle_v2 = ReleaseCycle(
            project_id=project.id,
            build_id="v2.0.0-build.202",
            commit_sha="ef015678ef01",
            event_id="deploy-v2-002",
            status="active"
        )
        db.add(cycle_v2)
        db.commit()
        db.refresh(cycle_v1)
        db.refresh(cycle_v2)

        ver_v1 = ChecklistVersion(release_id=cycle_v1.id, is_published=True)
        ver_v2 = ChecklistVersion(release_id=cycle_v2.id, is_published=True)
        db.add(ver_v1)
        db.add(ver_v2)
        db.commit()
        db.refresh(ver_v1)
        db.refresh(ver_v2)

        # AC-05: Free delivery above 1000 INR
        rule_ac05 = {
            "trusted_event": "order.completed",
            "predicate": "subtotal_minor >= 100000 AND delivery_fee_minor == 0"
        }

        item_ac05_v1 = ChecklistItem(
            checklist_version_id=ver_v1.id,
            criterion_key="AC-05",
            title="Free delivery on orders above INR 1,000",
            expected_outcome="delivery_fee == 0 when subtotal >= 100000",
            min_assurance_level="L4",
            verification_rule=rule_ac05
        )
        db.add(item_ac05_v1)

        item_ac05_v2 = ChecklistItem(
            checklist_version_id=ver_v2.id,
            criterion_key="AC-05",
            title="Free delivery on orders above INR 1,000",
            expected_outcome="delivery_fee == 0 when subtotal >= 100000",
            min_assurance_level="L4",
            verification_rule=rule_ac05
        )
        db.add(item_ac05_v2)
        db.commit()
        db.refresh(item_ac05_v1)
        db.refresh(item_ac05_v2)

        assign_v1 = Assignment(
            release_id=cycle_v1.id,
            item_id=item_ac05_v1.id,
            tester_id=user.id,
            status="not_started"
        )
        db.add(assign_v1)

        assign_v2 = Assignment(
            release_id=cycle_v2.id,
            item_id=item_ac05_v2.id,
            tester_id=user.id,
            status="not_started"
        )
        db.add(assign_v2)
        db.commit()
        db.refresh(assign_v1)
        db.refresh(assign_v2)

        return {
            "user_id": user.id,
            "project_id": project.id,
            "cycle_v1_id": cycle_v1.id,
            "cycle_v2_id": cycle_v2.id,
            "ver_v1_id": ver_v1.id,
            "ver_v2_id": ver_v2.id,
            "build_v1": cycle_v1.build_id,
            "build_v2": cycle_v2.build_id,
            "assign_v1_id": assign_v1.id,
            "assign_v2_id": assign_v2.id,
            "item_ac05_v1_id": item_ac05_v1.id
        }


def test_session_start_and_consent(test_setup):
    with Session(engine) as db:
        session, token = start_execution_session(db, test_setup["assign_v1_id"], test_setup["user_id"])
        assert session.id is not None
        assert len(token) > 20
        assert session.status == "active"
        assert session.consent_given is False

        # Verify assignment marked in_progress
        assignment = db.get(Assignment, test_setup["assign_v1_id"])
        assert assignment.status == "in_progress"

        # Record consent
        updated_session = set_session_consent(db, session.id, True)
        assert updated_session.consent_given is True


def test_shopflow_v1_bug_detected_as_inconsistent(test_setup):
    """
    ShopFlow v1.0.0 bug: charges INR 49 delivery fee on cart over INR 1,000.
    Deterministic verification engine must flag this as 'inconsistent' (contradictory outcome).
    """
    with Session(engine) as db:
        session, _ = start_execution_session(db, test_setup["assign_v1_id"], test_setup["user_id"])
        set_session_consent(db, session.id, True)

        # Ingest buggy backend event: subtotal 120000, but delivery fee was charged 4900
        event = ingest_authenticated_backend_event(
            db=db,
            session_id=session.id,
            event_id="order-evt-v1-buggy",
            event_type="order.completed",
            build_id=test_setup["build_v1"],
            operation_id="checkout-991",
            attributes={
                "order_id": "ORD-001",
                "subtotal_minor": 120000,
                "delivery_fee_minor": 4900,  # BUG in v1.0.0!
                "total_minor": 124900
            }
        )
        assert event.hash is not None

        # Submit session
        evaluated_session, reason = submit_session_and_evaluate(db, session.id)
        assert evaluated_session.achieved_assurance_level == "L4"
        assert evaluated_session.verification_status == "inconsistent"
        assert "violated rule" in reason or "contradictory" in reason.lower()

        # Check assignment status automatically updated to failed
        assignment = db.get(Assignment, test_setup["assign_v1_id"])
        assert assignment.status == "failed"
        assert "Contradictory" in assignment.notes


def test_shopflow_v2_fix_verified_as_pass(test_setup):
    """
    ShopFlow v2.0.0 fix: waives delivery fee (0) on cart over INR 1,000.
    Deterministic verification engine must flag this as 'verified'.
    """
    with Session(engine) as db:
        session, _ = start_execution_session(db, test_setup["assign_v2_id"], test_setup["user_id"])
        set_session_consent(db, session.id, True)

        # Ingest corrected backend event: subtotal 120000, delivery fee is 0
        event = ingest_authenticated_backend_event(
            db=db,
            session_id=session.id,
            event_id="order-evt-v2-fixed",
            event_type="order.completed",
            build_id=test_setup["build_v2"],
            operation_id="checkout-992",
            attributes={
                "order_id": "ORD-002",
                "subtotal_minor": 120000,
                "delivery_fee_minor": 0,  # CORRECT in v2.0.0!
                "total_minor": 120000
            }
        )
        assert event.hash is not None

        # Submit session
        evaluated_session, reason = submit_session_and_evaluate(db, session.id)
        assert evaluated_session.achieved_assurance_level == "L4"
        assert evaluated_session.verification_status == "verified"
        assert "verified against deterministic rule" in reason

        # Check assignment status automatically updated to passed
        assignment = db.get(Assignment, test_setup["assign_v2_id"])
        assert assignment.status == "passed"
        assert "verified" in assignment.notes.lower()


def test_wrong_build_id_rejection(test_setup):
    """
    An event with a different build ID cannot satisfy L4 for this session.
    """
    with Session(engine) as db:
        session, _ = start_execution_session(db, test_setup["assign_v2_id"], test_setup["user_id"])
        set_session_consent(db, session.id, True)

        # Event claims to be from v1.0.0 build, but session is running on v2.0.0
        with pytest.raises(HTTPException) as exc:
            ingest_authenticated_backend_event(
                db=db,
                session_id=session.id,
                event_id="order-evt-wrong-build",
                event_type="order.completed",
                build_id=test_setup["build_v1"],  # Wrong build!
                operation_id="checkout-wrong",
                attributes={
                    "subtotal_minor": 120000,
                    "delivery_fee_minor": 0
                }
            )
        assert exc.value.status_code == 400
        assert "build_id" in exc.value.detail


def test_l2_artifact_verification(test_setup):
    """
    Test L2 artifact upload with SHA256 checksum and storage verification.
    """
    with Session(engine) as db:
        # Create an item requiring only L2
        item_l2 = ChecklistItem(
            checklist_version_id=test_setup["ver_v1_id"],
            criterion_key="AC-08",
            title="UI Banner visual check",
            expected_outcome="Banner is rendered in brand colors",
            min_assurance_level="L2"
        )
        db.add(item_l2)
        db.commit()
        db.refresh(item_l2)

        assign_l2 = Assignment(
            release_id=test_setup["cycle_v1_id"],
            item_id=item_l2.id,
            tester_id=test_setup["user_id"],
            status="not_started"
        )
        db.add(assign_l2)
        db.commit()
        db.refresh(assign_l2)

        session, _ = start_execution_session(db, assign_l2.id, test_setup["user_id"])
        buf = io.BytesIO()
        Image.new("RGB", (150, 150), color="green").save(buf, format="PNG")
        artifact = save_artifact(
            db=db,
            session_id=session.id,
            filename="banner_screenshot.png",
            content_type="image/png",
            file_bytes=buf.getvalue()
        )
        assert artifact.sha256 is not None
        assert artifact.file_size > 0

        # Review artifact for QA compliance
        artifact.is_reviewed = True
        artifact.reviewed_at = datetime.now(timezone.utc)
        artifact.reviewed_by = test_setup["user_id"]
        artifact.review_notes = "Verified banner render"
        db.add(artifact)
        db.commit()

        evaluated_session, reason = submit_session_and_evaluate(db, session.id)
        assert evaluated_session.achieved_assurance_level == "L2"
        assert evaluated_session.verification_status == "verified"
