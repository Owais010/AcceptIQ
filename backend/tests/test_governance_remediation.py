import uuid
import pytest
from fastapi import HTTPException
from sqlmodel import Session, create_engine, select
from sqlmodel.pool import StaticPool

from app.models import User
from app.modules.organizations.models import Organization, Project, Membership, ProjectRole
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment
from app.modules.requirements.service import (
    is_document_locked,
    update_criterion_review,
    approve_document_version,
    calculate_requirement_coverage
)
from app.modules.releases.service import (
    publish_checklist_version,
    create_assignment,
    calculate_release_metrics
)

@pytest.fixture
def test_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool
    )
    # Create all tables in SQLite
    from sqlmodel import SQLModel
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session

def test_func_004_ambiguous_mandatory_rejected_from_approval(test_db):
    """FUNC-004: Approving an ambiguous or contradictory criterion must fail with HTTP 422."""
    doc = Document(
        project_id=uuid.uuid4(),
        filename="test.md",
        content_type="text/markdown",
        file_size=100,
        storage_path="test/path",
        sha256="abc123"
    )
    test_db.add(doc)
    test_db.commit()

    crit = AcceptanceCriterion(
        document_id=doc.id,
        project_id=doc.project_id,
        key="BR-01",
        title="Student login",
        criterion_text="Student must log in",
        source_location="Section 2.1",
        source_excerpt="Students must log in using portal credentials.",
        is_mandatory=True,
        ambiguity="ambiguous",
        status="draft"
    )
    test_db.add(crit)
    test_db.commit()

    user_id = uuid.uuid4()
    # Attempt to approve ambiguous criterion
    with pytest.raises(HTTPException) as exc:
        update_criterion_review(test_db, crit.id, user_id, {"status": "approved", "ambiguity": "ambiguous"})
    assert exc.value.status_code == 422
    assert "Resolve ambiguity before approving" in exc.value.detail

    # Coverage calculation excludes ambiguous criteria from readiness
    cov = calculate_requirement_coverage(test_db, doc.id)
    assert cov["mandatory_approved_percentage"] == 0.0
    assert cov["is_ready_for_cycle"] is False

def test_func_005_approved_baseline_is_immutable(test_db):
    """FUNC-005: Approved requirement baseline must strictly reject modifications (HTTP 409)."""
    user_id = uuid.uuid4()
    doc = Document(
        project_id=uuid.uuid4(),
        filename="test.md",
        content_type="text/markdown",
        file_size=100,
        storage_path="test/path",
        sha256="abc123",
        status="draft"
    )
    test_db.add(doc)
    test_db.commit()

    crit = AcceptanceCriterion(
        document_id=doc.id,
        project_id=doc.project_id,
        key="BR-01",
        title="Student login",
        criterion_text="Student must log in",
        source_location="Section 2.1",
        source_excerpt="Students must log in using portal credentials.",
        is_mandatory=True,
        ambiguity="clear",
        status="approved"
    )
    test_db.add(crit)
    test_db.commit()

    # Approve document version
    approve_document_version(test_db, doc, user_id)
    assert is_document_locked(test_db, doc.id) is True

    # Attempt to modify criterion in locked document
    with pytest.raises(HTTPException) as exc:
        update_criterion_review(test_db, crit.id, user_id, {"title": "Student login - LOCK TEST"})
    assert exc.value.status_code == 409
    assert "locked and immutable" in exc.value.detail

def test_func_007_checklist_publication_blocks_pending_rules(test_db):
    """FUNC-007: Checklist publication must block if unreviewed heuristic rules exist."""
    user_id = uuid.uuid4()
    cycle = ReleaseCycle(
        project_id=uuid.uuid4(),
        build_id="v1.0.0",
        event_id="evt_123",
        status="draft_review"
    )
    test_db.add(cycle)
    test_db.commit()

    cl_ver = ChecklistVersion(release_id=cycle.id, version_number=1, is_published=False)
    test_db.add(cl_ver)
    test_db.commit()

    # Item with unreviewed heuristic rule
    item = ChecklistItem(
        checklist_version_id=cl_ver.id,
        criterion_key="BR-01",
        title="Test item",
        expected_outcome="Success",
        is_mandatory=True,
        verification_rule={
            "is_heuristic_rule": True,
            "activated": False,
            "rule_id": "rule_01"
        }
    )
    test_db.add(item)
    test_db.commit()

    with pytest.raises(HTTPException) as exc:
        publish_checklist_version(test_db, cycle.id, user_id)
    assert exc.value.status_code == 400
    assert "require Business Analyst review" in exc.value.detail

def test_func_008_unauthorized_tester_assignment_rejected(test_db):
    """FUNC-008: Users without the project 'tester' role must be rejected with HTTP 403."""
    proj_id = uuid.uuid4()
    tester_id = uuid.uuid4()
    org = Organization(name='Synthetic assignment governance')
    test_db.add(org); test_db.flush()
    test_db.add(User(id=tester_id, email='qa-assignee@example.com', hashed_password='not-login'))
    test_db.add(Project(id=proj_id, organization_id=org.id, key='QA', name='Synthetic assignment scope'))
    test_db.add(Membership(organization_id=org.id, user_id=tester_id))
    test_db.commit()
    ba_user_id = uuid.uuid4()
    test_db.add(User(id=ba_user_id, email='qa-ba@example.com', hashed_password='not-login'))
    test_db.add(Membership(organization_id=org.id, user_id=ba_user_id))

    # ba_user has BA role, NOT tester role
    test_db.add(ProjectRole(project_id=proj_id, user_id=ba_user_id, role="ba"))
    # tester_user has tester role
    test_db.add(ProjectRole(project_id=proj_id, user_id=tester_id, role="tester"))
    test_db.commit()

    cycle = ReleaseCycle(project_id=proj_id, build_id="v1.0.0", event_id="evt_assign_1", status="active")
    test_db.add(cycle)
    test_db.commit()

    cl_ver = ChecklistVersion(release_id=cycle.id, is_published=True)
    test_db.add(cl_ver)
    test_db.commit()

    item = ChecklistItem(checklist_version_id=cl_ver.id, criterion_key="BR-01", title="Test item", expected_outcome="OK", is_mandatory=True)
    test_db.add(item)
    test_db.commit()

    # Assigning BA user as tester must fail with HTTP 403
    with pytest.raises(HTTPException) as exc:
        create_assignment(test_db, cycle.id, item.id, ba_user_id)
    assert exc.value.status_code == 403
    assert "active organization member with the 'tester' role" in exc.value.detail

    # Assigning legitimate tester succeeds
    assign = create_assignment(test_db, cycle.id, item.id, tester_id)
    assert assign is not None
    assert assign.tester_id == tester_id

def test_func_010_unassigned_mandatory_items_block_readiness(test_db):
    """FUNC-010: Releases with unassigned mandatory criteria must strictly block readiness."""
    proj_id = uuid.uuid4()
    tester_id = uuid.uuid4()
    org = Organization(name='Synthetic readiness governance')
    test_db.add(org); test_db.flush()
    test_db.add(User(id=tester_id, email='qa-readiness@example.com', hashed_password='not-login'))
    test_db.add(Project(id=proj_id, organization_id=org.id, key='QA', name='Synthetic readiness scope'))
    test_db.add(Membership(organization_id=org.id, user_id=tester_id))
    test_db.add(ProjectRole(project_id=proj_id, user_id=tester_id, role="tester"))

    cycle = ReleaseCycle(project_id=proj_id, build_id="v1.0.0", event_id="evt_metric_1", status="active")
    test_db.add(cycle)
    test_db.commit()

    cl_ver = ChecklistVersion(release_id=cycle.id, is_published=True)
    test_db.add(cl_ver)
    test_db.commit()

    # 2 mandatory items
    item1 = ChecklistItem(checklist_version_id=cl_ver.id, criterion_key="BR-01", title="Item 1", expected_outcome="OK", is_mandatory=True)
    item2 = ChecklistItem(checklist_version_id=cl_ver.id, criterion_key="BR-02", title="Item 2", expected_outcome="OK", is_mandatory=True)
    test_db.add(item1)
    test_db.add(item2)
    test_db.commit()

    # Only assign Item 1, leaving Item 2 unassigned
    assign1 = create_assignment(test_db, cycle.id, item1.id, tester_id)
    assign1.status = "passed"
    test_db.add(assign1)
    test_db.commit()

    # Calculate metrics
    metrics = calculate_release_metrics(test_db, cycle.id)
    assert metrics["is_ready_for_approval"] is False
    assert any("mandatory checklist item(s) have no tester assigned (BR-02)" in reason for reason in metrics["blocking_reasons"])
