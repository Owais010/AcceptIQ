"""L4 deterministic contract tests; not a live ShopFlow execution claim."""
import uuid
from datetime import timedelta
import pytest
from app.modules.evidence.engine import evaluate_session_evidence
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, utc_now

RULE = {'trusted_event': 'order.checkout_calculated',
        'required_attributes': ['subtotal_minor', 'delivery_fee_minor'],
        'predicate': '(subtotal_minor > 100000 AND delivery_fee_minor == 0) OR (subtotal_minor <= 100000 AND delivery_fee_minor == 8000)'}


def evaluate(attributes, *, foreign_session=False):
    session = ExecutionSession(assignment_id=uuid.uuid4(), tester_id=uuid.uuid4(), release_id=uuid.uuid4(),
        build_id='qa-v2', token_hash='qa-only', expires_at=utc_now() + timedelta(hours=1))
    event = EvidenceEvent(session_id=uuid.uuid4() if foreign_session else session.id,
        event_id=uuid.uuid4().hex, event_type='order.checkout_calculated', source='backend_service',
        trust_tier='authenticated_backend', hash='qa-only',
        payload={'build_id': session.build_id, 'attributes': attributes})
    return evaluate_session_evidence(session, 'L4', RULE, [event], [])


@pytest.mark.parametrize('subtotal,fee,status', [
    (99900, 8000, 'verified'), (100000, 8000, 'verified'), (100100, 0, 'verified'),
    (99900, 0, 'inconsistent'), (100000, 0, 'inconsistent'), (100100, 8000, 'inconsistent')])
def test_core_delivery_boundary(subtotal, fee, status):
    assert evaluate({'subtotal_minor': subtotal, 'delivery_fee_minor': fee})[1] == status


@pytest.mark.parametrize('attributes', [{}, {'subtotal_minor': 100100},
    {'subtotal_minor': '100100', 'delivery_fee_minor': 0},
    {'subtotal_minor': 100100, 'delivery_fee_minor': False},
    {'subtotal_minor': 100100.5, 'delivery_fee_minor': 0}, [], None])
def test_core_malformed_outcome_is_insufficient(attributes):
    assert evaluate(attributes)[1] == 'insufficient'


def test_core_foreign_session_event_cannot_verify():
    assert evaluate({'subtotal_minor': 100100, 'delivery_fee_minor': 0}, foreign_session=True)[1] != 'verified'
