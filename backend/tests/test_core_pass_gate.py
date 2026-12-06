"""Synthetic isolated QA; these API tests are not customer browser acceptance."""
import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session, select

from app.core.db import engine
from app.modules.evidence.models import ExecutionSession, utc_now
from app.modules.releases.models import Assignment, ChecklistItem
from app.modules.organizations.models import AuditEvent
from tests.conftest import sign_in
from tests.test_phase02_requirements import requirement
from tests.test_phase02_rules import rule_case
from tests.test_phase03_tester_workspace import workspace_setup, sign_backend_outcome


def start(client, identities, case):
    sign_in(client, identities, 'tester')
    res = client.post(f"/api/v1/assignments/{case['assignment_id']}/sessions/start")
    assert res.status_code == 201, res.text
    return res.json()['session']


def outcome(client, case, session):
    assert client.post(f"/api/v1/sessions/{session['id']}/consent", json={'consent': True}).status_code == 200
    body, headers = sign_backend_outcome(case['backend_secret'], {
        'session_id': session['id'], 'event_id': 'core-' + uuid.uuid4().hex,
        'event_type': 'order.checkout_calculated', 'build_id': session['build_id'],
        'operation_id': uuid.uuid4().hex,
        'attributes': {'subtotal_minor': 100100, 'delivery_fee_minor': 0}})
    res = client.post('/api/v1/integrations/evidence/outcome', content=body, headers=headers)
    assert res.status_code == 200, res.text


def workspace(client, case):
    res = client.get(f"/api/v1/assignments/{case['assignment_id']}/workspace")
    assert res.status_code == 200, res.text
    return res.json()


def test_core_submit_evidence_then_explicit_attestation(client, identities, workspace_setup):
    case = workspace_setup
    session = start(client, identities, case)
    assert not workspace(client, case)['pass_eligibility']['allowed']
    outcome(client, case, session)
    assert not workspace(client, case)['pass_eligibility']['allowed'], 'Active previews must not authorize pass'
    res = client.post(f"/api/v1/sessions/{session['id']}/submit", json={'tester_attestation': 'pending'})
    assert res.status_code == 200, res.text
    assert res.json()['verification_status'] == 'verified'
    ws = workspace(client, case)
    assert ws['assignment']['status'] == 'in_progress'
    assert ws['pass_eligibility']['allowed']
    res = client.put(f"/api/v1/assignments/{case['assignment_id']}/status",
                     json={'status': 'passed', 'notes': 'Synthetic QA tester explicitly attests this build.'})
    assert res.status_code == 200, res.text
    assert workspace(client, case)['assignment']['status'] == 'passed'
    with Session(engine) as db:
        events = db.exec(select(AuditEvent).where(AuditEvent.project_id == case['project_id'])).all()
        assert {'tester_attested', 'evidence_submitted', 'evidence_verified'} <= {event.action for event in events}


@pytest.mark.parametrize('change', ['wrong_build', 'new_active', 'cancelled', 'missing_evidence'])
def test_core_stale_or_unsubstantiated_verified_flag_cannot_pass(client, identities, workspace_setup, change):
    case = workspace_setup
    session = start(client, identities, case)
    outcome(client, case, session)
    assert client.post(f"/api/v1/sessions/{session['id']}/submit", json={'tester_attestation': 'pending'}).status_code == 200
    # Explicit corruption/legacy-record fixtures only in the owned test DB.
    with Session(engine) as db:
        row = db.get(ExecutionSession, uuid.UUID(session['id']))
        if change == 'wrong_build': row.build_id = 'other-build'
        elif change == 'cancelled': row.status = 'cancelled'
        else:
            row = ExecutionSession(assignment_id=case['assignment_id'], tester_id=case['tester_id'],
                release_id=case['release_id'], build_id=session['build_id'], token_hash='synthetic',
                started_at=utc_now() + timedelta(seconds=1), expires_at=utc_now() + timedelta(hours=1),
                status='active' if change == 'new_active' else 'submitted',
                verification_status='verified', achieved_assurance_level='L4')
        db.add(row); db.commit()
    assert not workspace(client, case)['pass_eligibility']['allowed']
    result = client.put(f"/api/v1/assignments/{case['assignment_id']}/status", json={'status': 'passed'})
    assert result.status_code == 400, result.text
    with Session(engine) as db:
        assert db.exec(select(AuditEvent).where(AuditEvent.action == 'tester_pass_rejected',
            AuditEvent.object_id == str(case['assignment_id']))).first() is not None


def test_core_omitted_attestation_does_not_pass(client, identities, workspace_setup):
    case = workspace_setup
    session = start(client, identities, case)
    outcome(client, case, session)
    assert client.post(f"/api/v1/sessions/{session['id']}/submit").status_code == 200
    assert workspace(client, case)['assignment']['status'] == 'in_progress'


def test_core_workspace_get_does_not_write_verification(client, identities, workspace_setup):
    case = workspace_setup
    session = start(client, identities, case)
    outcome(client, case, session)
    with Session(engine) as db:
        row = db.get(ExecutionSession, uuid.UUID(session['id']))
        row.verification_status = 'no_evidence'
        db.add(row); db.commit()
    assert workspace(client, case)['active_session']['verification_status'] == 'no_evidence'
    with Session(engine) as db:
        assert db.get(ExecutionSession, uuid.UUID(session['id'])).verification_status == 'no_evidence'


def test_core_l1_human_attestation_needs_no_telemetry(client, identities, workspace_setup):
    case = workspace_setup
    with Session(engine) as db:
        item = db.get(ChecklistItem, case['item_id'])
        item.min_assurance_level = 'L1'; item.verification_rule = {'self_report': True}
        db.add(item); db.commit()
    session = start(client, identities, case)
    gate = workspace(client, case)['pass_eligibility']
    assert gate['allowed'] and 'no independent' in gate['reason']
    assert client.post(f"/api/v1/sessions/{session['id']}/submit", json={'tester_attestation': 'passed'}).status_code == 200
    assert workspace(client, case)['assignment']['status'] == 'passed'
