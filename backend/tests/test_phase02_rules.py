"""Isolated QA rule review/publication regressions, never human acceptance."""
import copy
import uuid
import pytest
from sqlmodel import Session, select
from app.core.db import engine
from app.modules.organizations.models import Project, AuditEvent
from app.modules.releases.models import ChecklistVersion, ChecklistItem
from app.modules.releases.governance import rule_digest
from app.modules.evidence.engine import evaluate_predicate_string
from tests.test_phase02_requirements import requirement, approve
from tests.conftest import sign_in

ATTENDANCE_RULE = {
    'trusted_event': 'attendance.eligibility_evaluated',
    'required_attributes': ['attendance_percentage', 'eligible'],
    'predicate': '(attendance_percentage >= 75 AND eligible == true) OR (attendance_percentage < 75 AND eligible == false)',
    'provenance': {'kind': 'reviewer_configured', 'source': 'QA attendance requirement ATT-01'},
    'boundary_cases': [
        {'payload': {'attendance_percentage': 74, 'eligible': False}, 'expected': True},
        {'payload': {'attendance_percentage': 75, 'eligible': True}, 'expected': True},
        {'payload': {'attendance_percentage': 74, 'eligible': True}, 'expected': False},
        {'payload': {'attendance_percentage': 75, 'eligible': False}, 'expected': False}],
}

@pytest.fixture
def rule_case(client, identities, requirement):
    approve(client, requirement)
    with Session(engine) as db:
        project = db.get(Project, uuid.UUID(identities['project']))
        project.backend_signing_secret = 'synthetic-qa-instrumentation-only'
        db.add(project); db.commit()
    result = client.post(requirement[0] + '/releases/register', json={'build_id': 'qa-attendance-review'})
    assert result.status_code in (200, 201), result.text
    release_id = result.json()['id']
    base = f'/api/v1/releases/{release_id}/checklist'
    item = client.get(base).json()['items'][0]
    assert 'ShopFlow' not in str(item)
    response = client.put(base + f"/items/{item['id']}/rule", json={'expected_digest': item['review_digest'], 'rule': ATTENDANCE_RULE})
    assert response.status_code == 200, response.text
    return base, client.get(base).json()['items'][0]

def decide(client, base, item, decision='approved', **changes):
    return client.post(base + f"/items/{item['id']}/activate-rule", json={
        'decision': decision, 'expected_digest': item['review_digest'],
        'note': 'Synthetic QA review: inspect source, event mapping and 74/75 boundaries.',
        'confirm_instrumentation': True, **changes})


@pytest.mark.parametrize('payload,expected', [(case['payload'], case['expected']) for case in ATTENDANCE_RULE['boundary_cases']])
def test_phase02_attendance_boundaries(payload, expected):
    assert evaluate_predicate_string(ATTENDANCE_RULE['predicate'], payload) is expected


def test_phase02_pending_publication_does_not_approve(client, rule_case):
    base, item = rule_case
    assert client.post(base + '/publish').status_code == 400
    after = client.get(base).json()['items'][0]
    assert after['verification_rule']['review_status'] == 'pending'
    assert after['verification_rule']['activated'] is False
    assert decide(client, base, item, 'rejected').status_code == 200
    assert client.post(base + '/publish').status_code == 400


@pytest.mark.parametrize('change', ['missing_attributes','invalid_predicate','wrong_boundary','unconfirmed_instrumentation','stale_digest'])
def test_phase02_incomplete_or_stale_rule_rejected(client, rule_case, change):
    base, item = rule_case
    if change in ('unconfirmed_instrumentation','stale_digest'):
        update = {'confirm_instrumentation': False} if change == 'unconfirmed_instrumentation' else {'expected_digest': '0'*64}
        assert decide(client, base, item, **update).status_code in (409,422)
    else:
        rule = copy.deepcopy(ATTENDANCE_RULE)
        if change == 'missing_attributes': rule['required_attributes'] = []
        if change == 'invalid_predicate': rule['predicate'] = "__import__('os')"
        if change == 'wrong_boundary': rule['boundary_cases'][0]['expected'] = False
        assert client.put(base + f"/items/{item['id']}/rule", json={'expected_digest': item['review_digest'], 'rule': rule}).status_code == 200
        item = client.get(base).json()['items'][0]
        assert decide(client, base, item).status_code == 422
    assert client.get(base).json()['items'][0]['verification_rule']['activated'] is False


def test_phase02_rule_role_denial(client, identities, rule_case):
    base, item = rule_case
    sign_in(client, identities, 'tester')
    assert decide(client, base, item).status_code == 403
    assert client.post(base + '/publish').status_code == 403


def test_phase02_published_checklist_is_frozen_and_revision_separate(client, rule_case):
    base, item = rule_case
    assert decide(client, base, item).status_code == 200
    approved = client.get(base).json()['items'][0]
    response = client.post(base + '/publish')
    assert response.status_code == 200, response.text
    version = response.json()
    assert len(version['content_digest']) == 64
    assert version['items_snapshot'][0]['verification_rule'] == approved['verification_rule']
    assert decide(client, base, approved, 'rejected').status_code == 409
    assert client.put(base + f"/items/{item['id']}/rule", json={'expected_digest': item['review_digest'], 'rule': ATTENDANCE_RULE}).status_code == 409
    assert client.post(base + '/revisions').status_code == 201
    revised = client.get(base).json()
    assert revised['version']['is_published'] is False
    assert revised['items'][0]['id'] != item['id']
    assert revised['items'][0]['verification_rule']['activated'] is False
    with Session(engine) as db:
        original = db.get(ChecklistVersion, uuid.UUID(version['id']))
        assert original.content_digest == version['content_digest']
        assert original.items_snapshot == version['items_snapshot']
        events = db.exec(select(AuditEvent)).all()
        assert any(e.action == 'verification_rule_reviewed' for e in events)
        assert any(e.action == 'checklist_published' for e in events)


def test_phase02_rule_change_requires_rereview(client, rule_case):
    base, item = rule_case
    assert decide(client, base, item).status_code == 200
    approved = client.get(base).json()['items'][0]
    assert client.put(base + f"/items/{item['id']}/rule", json={'expected_digest': approved['review_digest'], 'rule': ATTENDANCE_RULE}).status_code == 200
    assert client.post(base + '/publish').status_code == 400
