"""Readiness must distrust stale labels and honor current assignment ownership."""
import pytest
from sqlmodel import Session, select
from app.core.db import engine
from app.models import User
from app.modules.evidence.models import ExecutionSession, EvidenceEvent
from app.modules.organizations.models import ProjectRole
from app.modules.releases.models import Assignment
from app.modules.signoff.engine import evaluate_readiness_gate
from tests.test_phase02_readiness import readiness_setup


@pytest.mark.parametrize('damage', ['deleted_event', 'contradiction', 'foreign_tester', 'revoked_role', 'inactive_tester'])
def test_core_readiness_rejects_stale_verified_labels(readiness_setup, damage):
    with Session(engine) as db:
        session = db.get(ExecutionSession, readiness_setup['sess2_id'])
        assignment = db.get(Assignment, session.assignment_id)
        event = db.exec(select(EvidenceEvent).where(EvidenceEvent.session_id == session.id)).one()
        if damage == 'deleted_event':
            db.delete(event)
        elif damage == 'contradiction':
            event.payload = {**event.payload, 'attributes': {'attendance_percentage': 74, 'eligible': True}}
            db.add(event)
        elif damage == 'foreign_tester':
            session.tester_id = readiness_setup['owner_id']
            db.add(session)
        elif damage == 'revoked_role':
            for role in db.exec(select(ProjectRole).where(ProjectRole.user_id == assignment.tester_id, ProjectRole.role == 'tester')).all():
                db.delete(role)
        else:
            tester = db.get(User, assignment.tester_id)
            tester.is_active = False
            db.add(tester)
        db.commit()
        ready, blockers, metrics = evaluate_readiness_gate(db, readiness_setup['cycle_id'])
        assert not ready, damage
        assert blockers
        assert metrics['passed_mandatory'] < metrics['mandatory_count']
        # Read-only readiness must not rewrite the old result to manufacture consistency.
        db.refresh(session)
        assert session.verification_status == 'verified'


def test_core_readiness_excludes_removed_assignment_history(readiness_setup):
    with Session(engine) as db:
        original = db.get(Assignment, readiness_setup['assign2_id'])
        history = Assignment(release_id=original.release_id, item_id=original.item_id,
                             tester_id=original.tester_id, status='removed', is_required=True)
        db.add(history); db.commit()
        ready, blockers, metrics = evaluate_readiness_gate(db, readiness_setup['cycle_id'])
        assert ready, blockers
        assert metrics['total_required_assignments'] == 2
        assert metrics['passed_required_assignments'] == 2
