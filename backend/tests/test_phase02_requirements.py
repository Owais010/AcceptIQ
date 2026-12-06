"""Synthetic QA governance regressions; never human business sign-off."""
import hashlib
import json
import uuid

import pytest
from sqlmodel import Session, select

from app.core.db import engine
from app.modules.organizations.models import AuditEvent
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.requirements.service import run_extraction_for_document
from fastapi import HTTPException
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from tests.conftest import sign_in


@pytest.fixture
def requirement(client, identities):
    sign_in(client, identities)
    base = f"/api/v1/projects/{identities['project']}"
    response = client.post(base + '/documents/upload', files={
        'file': ('qa-attendance.md', b'# Attendance\nStudents require at least 75 percent attendance.', 'text/markdown')})
    assert response.status_code == 201, response.text
    document = response.json()
    response = client.post(base + f"/documents/{document['id']}/criteria", json={
        'key': 'ATT-01', 'title': 'Attendance eligibility',
        'criterion_text': 'Attendance of at least 75 percent is eligible.', 'is_mandatory': True})
    assert response.status_code == 201, response.text
    return base, document, response.json()


@pytest.mark.parametrize('ambiguity', ['ambiguous', 'contradictory'])
def test_phase02_unresolved_review_and_baseline(client, requirement, ambiguity):
    base, document, criterion = requirement
    url = base + f"/criteria/{criterion['id']}"
    assert client.put(url, json={'ambiguity': ambiguity}).status_code == 200
    denied = client.put(url, json={'status': 'approved'})
    assert denied.status_code == 422
    assert client.post(base + f"/documents/{document['id']}/approve").status_code == 400
    coverage = client.get(base + f"/documents/{document['id']}/coverage").json()
    assert coverage['ready_mandatory_count'] == 0
    assert not coverage['is_ready_for_cycle']
    resolved = client.put(url, json={'ambiguity': 'clear', 'status': 'approved',
        'review_note': 'QA clarification: attendance includes completed teaching sessions.'})
    assert resolved.status_code == 200, resolved.text
    assert client.get(base + f"/documents/{document['id']}/criteria").json()[0]['ambiguity'] == 'clear'
    with Session(engine) as db:
        events = db.exec(select(AuditEvent).where(AuditEvent.object_id == criterion['id'])).all()
        assert any(e.action == 'criterion_review_rejected' for e in events)
        assert any(e.action == 'criterion_reviewed' and e.details.get('review_note') for e in events)


@pytest.mark.parametrize('field,value', [('status', 'invented'), ('ambiguity', 'probably'), ('title', '')])
def test_phase02_invalid_review_values(client, requirement, field, value):
    base, _, criterion = requirement
    assert client.put(base + f"/criteria/{criterion['id']}", json={field: value}).status_code == 422


def approve(client, requirement):
    base, document, criterion = requirement
    assert client.put(base + f"/criteria/{criterion['id']}", json={'status': 'approved'}).status_code == 200
    response = client.post(base + f"/documents/{document['id']}/approve")
    assert response.status_code == 200, response.text
    return response.json()


def test_phase02_baseline_digest_and_revision(client, requirement):
    baseline = approve(client, requirement)
    base, document, criterion = requirement
    digest = hashlib.sha256(json.dumps(baseline['criteria_snapshot'], sort_keys=True,
        separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    assert baseline.get('content_digest') == digest
    revision = client.post(base + f"/documents/{document['id']}/revisions")
    assert revision.status_code == 201, revision.text
    assert revision.json()['parent_document_id'] == document['id']
    revision_criteria = client.get(base + f"/documents/{revision.json()['id']}/criteria").json()
    assert revision_criteria[0]['status'] == 'draft'
    assert client.put(base + f"/criteria/{revision_criteria[0]['id']}", json={'title': 'Revised attendance'}).status_code == 200
    with Session(engine) as db:
        frozen = db.get(DocumentVersion, uuid.UUID(baseline['id']))
        assert frozen.criteria_snapshot == baseline['criteria_snapshot']
        assert frozen.content_digest == digest
        assert db.get(AcceptanceCriterion, uuid.UUID(criterion['id'])).title == criterion['title']


def test_phase02_worker_cannot_extract_locked_baseline(client, requirement):
    approve(client, requirement)
    with Session(engine) as db:
        document = db.get(Document, uuid.UUID(requirement[1]['id']))
        with pytest.raises(HTTPException) as denied:
            run_extraction_for_document(db, document, mode='fixture', replace_drafts=True)
        assert denied.value.status_code == 409


@pytest.mark.parametrize('operation', ['edit', 'delete', 'mandatory', 'insert', 'extract', 'extract-async', 'approve'])
def test_phase02_all_baseline_mutations_rejected(client, requirement, operation):
    baseline = approve(client, requirement)
    base, document, criterion = requirement
    url = base + f"/documents/{document['id']}"
    criterion_url = base + f"/criteria/{criterion['id']}"
    if operation == 'edit':
        response = client.put(criterion_url, json={'title': 'LOCK TEST'})
    elif operation == 'mandatory':
        response = client.put(criterion_url, json={'is_mandatory': False})
    elif operation == 'delete':
        response = client.delete(criterion_url)
    elif operation == 'insert':
        response = client.post(url + '/criteria', json={'key': 'ATT-02', 'title': 'Extra criterion', 'criterion_text': 'New criterion must not be added.'})
    else:
        response = client.post(url + '/' + operation)
    assert response.status_code == 409, response.text
    with Session(engine) as db:
        assert db.get(DocumentVersion, uuid.UUID(baseline['id'])).criteria_snapshot == baseline['criteria_snapshot']
        assert any(e.action == 'baseline_modification_rejected' for e in db.exec(select(AuditEvent).where(AuditEvent.project_id == uuid.UUID(document['project_id']))).all())


@pytest.mark.skipif(engine.dialect.name != 'postgresql', reason='Row-lock regression requires the isolated PostgreSQL runner')
def test_phase02_concurrent_edit_waits_for_baseline_approval(client, requirement, identities):
    from app.modules.requirements.service import lock_document, approve_document_version, update_criterion_review
    base, document, criterion = requirement
    assert client.put(base + f"/criteria/{criterion['id']}", json={'status': 'approved'}).status_code == 200
    started = Event()
    user_id = uuid.UUID(identities['admin']['id'])
    def edit():
        with Session(engine) as db:
            started.set()
            try:
                update_criterion_review(db, uuid.UUID(criterion['id']), user_id, {'title': 'Concurrent LOCK TEST'})
                return 200
            except HTTPException as error:
                return error.status_code
    with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as db:
        doc = lock_document(db, uuid.UUID(document['id']))
        pending = pool.submit(edit)
        assert started.wait(5)
        # Observe the actual database waiter rather than assuming a timing delay proves locking.
        from sqlalchemy import text
        import time
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with engine.connect() as observer:
                blocked = observer.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()")).scalar()
            if blocked:
                break
            time.sleep(.02)
        assert blocked, 'Concurrent mutation did not wait on the parent document lock'
        approve_document_version(db, doc, user_id)
        assert pending.result(timeout=5) == 409
    assert client.get(base + f"/documents/{document['id']}/criteria").json()[0]['title'] == criterion['title']


def test_phase02_release_uses_snapshot_and_revision_does_not_rebind(client, requirement, identities):
    from app.modules.releases.service import ingest_deployment_event, generate_checklist_from_version
    from app.modules.releases.models import ReleaseCycle, ChecklistItem, ChecklistVersion
    baseline = approve(client, requirement)
    base, document, criterion = requirement
    with Session(engine) as db:
        cycle = ingest_deployment_event(db, project_id=uuid.UUID(identities['project']),
            environment='staging', build_id='qa-snapshot-1', event_id='qa-snapshot-1', source='manual')
        cycle_id = cycle.id
        checklist = db.exec(select(ChecklistVersion).where(ChecklistVersion.release_id == cycle.id)).one()
        assert db.exec(select(ChecklistItem).where(ChecklistItem.checklist_version_id == checklist.id)).one().title == criterion['title']
    revision = client.post(base + f"/documents/{document['id']}/revisions").json()
    new = client.get(base + f"/documents/{revision['id']}/criteria").json()[0]
    assert client.put(base + f"/criteria/{new['id']}", json={'title': 'Changed revision', 'status': 'approved'}).status_code == 200
    assert client.post(base + f"/documents/{revision['id']}/approve").status_code == 200
    with Session(engine) as db:
        assert str(db.get(ReleaseCycle, cycle_id).document_version_id) == baseline['id']
        assert db.get(DocumentVersion, uuid.UUID(baseline['id'])).content_digest == baseline['content_digest']
