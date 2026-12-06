"""Synthetic schema fixtures; marker counts never substitute for replay content."""
import uuid
import pytest
from app.modules.evidence.engine import check_meaningful_rrweb
from app.modules.evidence.models import EvidenceEvent


@pytest.mark.parametrize('stream', [None, [],
    [{'type': 4, 'data': {}, 'timestamp': 1}, {'type': 3, 'data': {}, 'timestamp': 2}],
    [{'type': 4, 'data': {}, 'timestamp': 1}, {'type': 2, 'data': {'node': {}}, 'timestamp': 2}]])
def test_core_rrweb_marker_or_empty_document_is_not_replay(stream):
    sid = uuid.uuid4()
    payload = {'total_events': 100}
    if stream is not None:
        payload['events'] = stream
    event = EvidenceEvent(session_id=sid, event_id=uuid.uuid4().hex,
        source='browser_rrweb', event_type='rrweb.batch_recorded',
        trust_tier='browser_untrusted', payload=payload, hash='unit-test')
    assert not check_meaningful_rrweb([event], sid)


def test_core_rrweb_foreign_session_does_not_supply_replay():
    event = EvidenceEvent(session_id=uuid.uuid4(), event_id=uuid.uuid4().hex,
        source='browser_rrweb', event_type='rrweb.batch_recorded',
        trust_tier='browser_untrusted', hash='unit-test', payload={'total_events': 2, 'events': [
            {'type': 4, 'data': {}, 'timestamp': 1},
            {'type': 2, 'data': {'node': {'type': 0, 'id': 1, 'childNodes': [{'type': 2, 'id': 2, 'tagName': 'html'}]}}, 'timestamp': 2}]})
    assert not check_meaningful_rrweb([event], uuid.uuid4())
