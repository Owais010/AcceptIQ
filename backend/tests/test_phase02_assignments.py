"""Tester eligibility and retained assignment history on owned QA PostgreSQL."""
import uuid
import pytest
from sqlmodel import Session, select
from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Membership, ProjectRole, AuditEvent
from app.modules.releases.models import Assignment
from app.modules.evidence.models import ExecutionSession
from tests.test_phase02_requirements import requirement
from tests.test_phase02_rules import rule_case
from tests.conftest import sign_in


@pytest.mark.parametrize('condition', ['org_only','ba_only','inactive_user','revoked_membership','cross_tenant','revoked_role'])
def test_phase02_ineligible_tester_hidden_and_rejected(client, identities, rule_case, condition):
    base, item = rule_case
    release_id = base.split('/')[-2]
    project_id = uuid.UUID(identities['project'])
    with Session(engine) as db:
        user = User(email=f'qa-{uuid.uuid4().hex}@example.com', hashed_password='not-a-login-credential', is_active=condition != 'inactive_user')
        db.add(user); db.flush()
        db.add(Membership(user_id=user.id, organization_id=uuid.UUID(identities['other_org'] if condition == 'cross_tenant' else identities['org']), active=condition != 'revoked_membership'))
        if condition not in {'org_only','revoked_role'}:
            db.add(ProjectRole(user_id=user.id, project_id=project_id, role='ba' if condition == 'ba_only' else 'tester'))
        db.commit(); user_id = str(user.id)
    listed = client.get(f'/api/v1/projects/{project_id}/testers')
    assert listed.status_code == 200
    assert user_id not in [tester['id'] for tester in listed.json()]
    response = client.post(f'/api/v1/releases/{release_id}/assignments', json={'item_id': item['id'], 'tester_id': user_id})
    assert response.status_code == 403, response.text
    with Session(engine) as db:
        assert not db.exec(select(Assignment).where(Assignment.tester_id == uuid.UUID(user_id))).all()
        assert db.exec(select(AuditEvent).where(AuditEvent.action == 'assignment_rejected', AuditEvent.object_id == user_id)).first()


def test_phase02_revocation_prevents_execution_and_submission(client, identities, rule_case):
    base, item = rule_case
    release_id = base.split('/')[-2]
    response = client.post(f'/api/v1/releases/{release_id}/assignments', json={'item_id': item['id'], 'tester_id': identities['tester']['id']})
    assert response.status_code == 201, response.text
    assignment = response.json()
    sign_in(client, identities, 'tester')
    response = client.post(f"/api/v1/assignments/{assignment['id']}/sessions/start")
    assert response.status_code == 201, response.text
    execution = response.json()['session']
    with Session(engine) as db:
        role = db.exec(select(ProjectRole).where(ProjectRole.project_id == uuid.UUID(identities['project']),
            ProjectRole.user_id == uuid.UUID(identities['tester']['id']), ProjectRole.role == 'tester')).one()
        db.delete(role); db.commit()
    assert client.post(f"/api/v1/assignments/{assignment['id']}/sessions/start").status_code == 403
    response = client.post(f"/api/v1/sessions/{execution['id']}/submit", json={'tester_attestation': 'passed'})
    assert response.status_code == 403, response.text
    with Session(engine) as db:
        assert db.get(ExecutionSession, uuid.UUID(execution['id'])).status == 'active'


def test_phase02_reassignment_retains_history_and_resets_execution(client, identities, rule_case):
    base, item = rule_case
    release_id = base.split('/')[-2]
    with Session(engine) as db:
        db.add(ProjectRole(project_id=uuid.UUID(identities['project']), user_id=uuid.UUID(identities['owner']['id']), role='tester'))
        db.commit()
    assigned = client.post(f'/api/v1/releases/{release_id}/assignments', json={'item_id': item['id'], 'tester_id': identities['tester']['id']})
    assert assigned.status_code == 201
    previous = assigned.json()
    replacement = client.patch(f"/api/v1/releases/{release_id}/assignments/{previous['id']}", json={'item_id': item['id'], 'tester_id': identities['owner']['id']})
    assert replacement.status_code == 200, replacement.text
    assert replacement.json()['id'] != previous['id']
    assert replacement.json()['status'] == 'not_started'
    assert client.delete(f"/api/v1/releases/{release_id}/assignments/{replacement.json()['id']}").status_code == 204
    active = client.get(f'/api/v1/releases/{release_id}/assignments').json()
    assert active == []
    history = client.get(f'/api/v1/releases/{release_id}/assignment-history').json()
    assert len(history['removed_assignments']) == 2
    assert {e['action'] for e in history['events']} == {'tester_assigned','tester.reassigned','tester.unassigned'}
