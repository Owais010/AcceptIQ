"""RELEASE-004 regressions: Worker lease heartbeat, crash recovery, and external delivery idempotency."""
import time
import uuid
from datetime import timedelta

from sqlmodel import Session

from app.core.db import engine
from app.models import User
from app.modules.issues.jira import JiraAdapter
from app.modules.issues.models import IssueRecord
from app.modules.issues.service import check_and_dispatch_reminders, sync_issue_to_jira
from app.modules.organizations.models import ActionToken, Membership, Organization, Project
from app.modules.organizations.service import digest
from app.modules.releases.models import Assignment, ChecklistItem, ChecklistVersion, ReleaseCycle, utc_now
from app.modules.releases.queue import claim_next_job, complete_job, enqueue_job
from app.modules.requirements.models import AIExtractionCache, Document
from app.worker import run_worker_iteration


def _setup_worker_context():
    with Session(engine) as db:
        u = User(email=f"rel004-{uuid.uuid4().hex[:8]}@example.com", hashed_password="pw", full_name="Rel004 User", is_active=True)
        db.add(u)
        db.flush()
        org = Organization(name=f"Rel004 Org {uuid.uuid4().hex[:6]}", slug=f"rel004-{uuid.uuid4().hex[:6]}", created_by_id=u.id)
        db.add(org)
        db.flush()
        db.add(Membership(organization_id=org.id, user_id=u.id, is_admin=True))
        proj = Project(organization_id=org.id, name="Rel004 Proj", key="R4", staging_origin="https://staging.example.com")
        db.add(proj)
        db.flush()
        cycle = ReleaseCycle(
            project_id=proj.id, build_id="v4.0.0", commit_sha="deadbeef",
            event_id=f"ev-{uuid.uuid4().hex[:6]}", status="active",
            deadline=utc_now() + timedelta(hours=2),
        )
        db.add(cycle)
        db.flush()
        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.flush()
        item = ChecklistItem(checklist_version_id=ver.id, criterion_key="AC-01", title="Rule", expected_outcome="ok", min_assurance_level="L1")
        db.add(item)
        db.flush()
        asgn = Assignment(release_id=cycle.id, item_id=item.id, tester_id=u.id, status="pending")
        db.add(asgn)
        db.commit()
        return u.id, u.email, org.id, proj.id, cycle.id


def test_release_004_long_job_heartbeat_prevents_steal_and_stale_complete(monkeypatch):
    # Drain any unrelated queued jobs cleanly using a custom kind with claim/lease verification
    with Session(engine) as db:
        key = f"long-hb-{uuid.uuid4().hex}"
        job = enqueue_job(db, kind="custom.long_test", idempotency_key=key, payload={"duration": 1})

    from app.modules.releases.models import JobOutbox

    seen = {"orig": None, "extended": None, "competing_claim": "untested"}

    def slow_process(proc_db, claimed_job):
        if claimed_job.id == job.id:
            seen["orig"] = claimed_job.lease_until
            time.sleep(2.4)  # Heartbeat ticks every lease_seconds/3 (~1s) for lease_seconds=3
            with Session(engine) as check_db:
                cur = check_db.get(JobOutbox, job.id)
                seen["extended"] = cur.lease_until if cur else None
                seen["competing_claim"] = claim_next_job(check_db, worker_id="hb-intruder", lease_seconds=30)
        return True

    monkeypatch.setattr("app.worker.process_single_job", slow_process)

    with Session(engine) as db:
        processed = run_worker_iteration(db, worker_id="hb-worker-1", lease_seconds=3)
        assert processed == job.id
        refreshed = db.get(JobOutbox, job.id)
        assert refreshed is not None
        assert refreshed.status == "succeeded"
        assert seen["orig"] is not None and seen["extended"] is not None
        assert seen["extended"] > seen["orig"]
        assert seen["competing_claim"] is None  # Protected against duplicate steal during long job

    # Also verify stale worker CANNOT overwrite a job stolen after real lease expiry
    with Session(engine) as db:
        key2 = f"stale-ow-{uuid.uuid4().hex}"
        job2 = enqueue_job(db, kind="custom.stale", idempotency_key=key2, payload={})
        c1 = claim_next_job(db, worker_id="stalled-worker", lease_seconds=1)
        assert c1 and c1.id == job2.id
        c1.lease_until = utc_now() - timedelta(seconds=5)
        db.add(c1)
        db.commit()
        c2 = claim_next_job(db, worker_id="recovery-worker", lease_seconds=60)
        assert c2 and c2.id == job2.id and c2.locked_by == "recovery-worker"
        assert complete_job(db, job2.id, worker_id="stalled-worker") is False
        assert complete_job(db, job2.id, worker_id="recovery-worker") is True


def test_release_004_jira_sync_does_not_duplicate_on_retry():
    uid, _, _, _, cycle_id = _setup_worker_context()
    calls = []

    class CountingJiraAdapter(JiraAdapter):
        def create_issue(self, project_key, summary, description, severity, custom_fields=None):
            calls.append((project_key, summary, (custom_fields or {}).get("customfield_idempotency_key")))
            return "PROJ-901", "https://jira.example/browse/PROJ-901", {"ticket_id": "901"}

    with Session(engine) as db:
        issue = IssueRecord(release_id=cycle_id, reporter_id=uid, title="Checkout bug", description="Wrong fee", severity="critical")
        db.add(issue)
        db.commit()
        db.refresh(issue)
        adapter = CountingJiraAdapter()
        synced_first = sync_issue_to_jira(db, issue.id, adapter=adapter)
        assert synced_first.external_key == "PROJ-901"
        assert len(calls) == 1
        assert calls[0][2] == f"acceptiq-issue-{issue.id}"

        # Simulate crashed worker recovery attempting to run sync_issue_to_jira a second time
        synced_second = sync_issue_to_jira(db, issue.id, adapter=adapter)
        assert synced_second.external_key == "PROJ-901"
        assert len(calls) == 1  # Strictly idempotent; zero duplicate Jira tickets!


def test_release_004_email_invitation_idempotent_after_crash_recovery(monkeypatch):
    uid, _, org_id, proj_id, _ = _setup_worker_context()
    sends = []

    def fake_send(email, subject, path, token):
        sends.append((email, token))

    monkeypatch.setattr("app.modules.organizations.service.send_action_email", fake_send)
    raw_token = f"tok-{uuid.uuid4().hex}"

    with Session(engine) as db:
        db.add(ActionToken(token_hash=digest(raw_token), kind="invite", email="newbie@example.com", organization_id=org_id, project_id=proj_id, roles=["tester"], expires_at=utc_now() + timedelta(days=1)))
        job = enqueue_job(
            db, kind="email.invitation", idempotency_key=f"inv-{uuid.uuid4().hex}",
            payload={"email": "newbie@example.com", "subject": "Invite", "path": "invite/accept", "token": raw_token},
        )
        db.commit()

        # Simulate worker 1 sending external email cleanly before simulated lease expiry/re-claim
        claimed = claim_next_job(db, worker_id="w1", lease_seconds=60)
        assert claimed and claimed.id == job.id
        from app.worker import process_single_job
        process_single_job(db, claimed)
        assert len(sends) == 1

        # Simulate worker 1 crashing before complete_job and worker 2 recovering the stale job
        claimed.lease_until = utc_now() - timedelta(seconds=5)
        db.add(claimed)
        db.commit()

        recovered_id = run_worker_iteration(db, worker_id="w2", lease_seconds=60)
        assert recovered_id == job.id
        assert len(sends) == 1  # Strictly skipped duplicate external email send!


def test_release_004_ai_extraction_and_reminder_idempotency(monkeypatch):
    uid, email, org_id, proj_id, cycle_id = _setup_worker_context()
    llm_calls = []

    def fake_cloudflare(text_chunk, model="@cf/google/gemma-4-26b-a4b-it", chunk_heading="Section"):
        llm_calls.append(model)
        from app.modules.requirements.ai import CriterionExtractionItem
        return [
            CriterionExtractionItem(
                key="BR-01", title="Valid Rule", criterion_text="Users MUST sign in securely.",
                source_location="Section 1", source_excerpt="Users MUST sign in securely.",
                is_mandatory=True, ambiguity="clear", missing_details=None,
            )
        ], 12.0, 20, 10

    monkeypatch.setattr("app.modules.requirements.ai.extract_criteria_cloudflare", fake_cloudflare)

    with Session(engine) as db:
        proj = db.get(Project, proj_id)
        proj.ai_processing_authorized = True
        db.add(proj)
        text_body = "# Spec\n### BR-01 Valid Rule\nUsers MUST sign in securely."
        import hashlib
        sha = hashlib.sha256(text_body.encode()).hexdigest()
        doc = Document(
            project_id=proj_id, filename="spec.md", content_type="text/markdown",
            file_size=len(text_body), sha256=sha, storage_path="s3://spec.md",
            status="parsed", extracted_text=text_body,
        )
        db.add(doc)
        db.commit()
        db.refresh(doc)

        from app.modules.requirements.service import run_extraction_for_document
        run_extraction_for_document(db, doc, mode="live", provider="cloudflare", authorized=True)
        assert len(llm_calls) == 1

        # Retry/re-run via worker must hit AIExtractionCache cleanly with ZERO extra external LLM calls
        job = enqueue_job(
            db, kind="ai.extraction", idempotency_key=f"ai-{uuid.uuid4().hex}",
            payload={"document_id": str(doc.id), "mode": "live", "provider": "cloudflare", "authorized": True},
        )
        run_worker_iteration(db, worker_id="w-ai", lease_seconds=120)
        db.refresh(job)
        assert job.status == "succeeded"
        assert len(llm_calls) == 1

    # Also verify reminder dispatch calls 3-arg send_notification_email properly and deduplicates retries
    mail_sent = []
    monkeypatch.setattr("app.modules.issues.service.send_notification_email", lambda to, subj, body: mail_sent.append((to, subj, body)))
    with Session(engine) as db:
        first = check_and_dispatch_reminders(db, release_id=cycle_id)
        second = check_and_dispatch_reminders(db, release_id=cycle_id)
        assert len(first) == 1
        assert len(second) == 0
        assert len(mail_sent) == 1 and mail_sent[0][0] == email
