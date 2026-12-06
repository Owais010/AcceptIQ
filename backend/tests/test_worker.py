import uuid
from datetime import datetime, timezone, timedelta
import pytest
from sqlmodel import Session, select

from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Organization, Project
from app.modules.releases.models import ReleaseCycle, JobOutbox, utc_now
from app.modules.releases.queue import enqueue_job, claim_next_job, complete_job, fail_job
from app.modules.issues.models import IssueRecord
from app.worker import run_worker_iteration, process_single_job

@pytest.fixture
def worker_setup():
    with Session(engine) as db:
        user = User(email=f"worker-test-{uuid.uuid4().hex[:6]}@example.com", hashed_password="pw", full_name="Worker Tester", is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)

        org = Organization(name="Worker Org", slug=f"worker-org-{uuid.uuid4().hex[:6]}", created_by_id=user.id)
        db.add(org)
        db.commit()
        db.refresh(org)

        project = Project(name="Worker Project", key="WRK", staging_origin="http://localhost:4173", organization_id=org.id)
        db.add(project)
        db.commit()
        db.refresh(project)

        cycle = ReleaseCycle(project_id=project.id, build_id="v1.0.0", commit_sha="abcdef", event_id="ev-worker-01", status="active")
        db.add(cycle)
        db.commit()
        db.refresh(cycle)

        return {
            "user_id": user.id,
            "project_id": project.id,
            "cycle_id": cycle.id
        }

def test_enqueue_and_claim_job(worker_setup):
    with Session(engine) as db:
        key = f"test-idemp-{uuid.uuid4().hex}"
        job = enqueue_job(db, kind="custom.job", idempotency_key=key, payload={"sample": "data"})
        assert job.status == "queued"
        assert job.attempts == 0

        # Claim the job
        worker_id = "test-worker-01"
        claimed = claim_next_job(db, worker_id=worker_id, lease_seconds=30)
        assert claimed is not None
        assert claimed.id == job.id
        assert claimed.status == "running"
        assert claimed.locked_by == worker_id
        assert claimed.attempts == 1

        # Complete the job
        complete_job(db, claimed.id)
        db.refresh(job)
        assert job.status == "succeeded"
        assert job.locked_by is None

def test_worker_iteration_jira_sync(worker_setup):
    with Session(engine) as db:
        # Create an issue
        issue = IssueRecord(
            release_id=worker_setup["cycle_id"],
            reporter_id=worker_setup["user_id"],
            title="Worker sync test defect",
            severity="major",
            status="open"
        )
        db.add(issue)
        db.commit()
        db.refresh(issue)

        # Enqueue jira sync job
        key = f"jira-sync-{issue.id}"
        job = enqueue_job(db, kind="jira.sync", idempotency_key=key, payload={"issue_id": str(issue.id)})

        # Process with worker
        processed_id = run_worker_iteration(db, worker_id="test-worker-jira")
        assert processed_id == job.id

        db.refresh(job)
        assert job.status == "succeeded"

        # Verify issue was synchronized to Jira sandbox
        db.refresh(issue)
        assert issue.external_key is not None
        assert issue.status == "synced"
        assert issue.external_key.startswith("SANDBOX-WRK-")

def test_job_failure_retry_and_dead_letter():
    with Session(engine) as db:
        key = f"fail-job-{uuid.uuid4().hex}"
        job = enqueue_job(db, kind="jira.sync", idempotency_key=key, payload={})  # Missing issue_id will raise ValueError

        # Run iteration 1 - should fail and enter 'retrying'
        run_worker_iteration(db, worker_id="fail-worker")
        db.refresh(job)
        assert job.status == "retrying"
        assert job.attempts == 1
        assert "payload missing 'issue_id'" in (job.last_error or "")

        # Simulate exceeding max attempts
        job.attempts = 4
        db.add(job)
        db.commit()

        # Run iteration 5 - should dead_letter
        # Temporarily backdate lease_until so it can be claimed again
        job.lease_until = utc_now() - timedelta(seconds=10)
        db.add(job)
        db.commit()

        run_worker_iteration(db, worker_id="fail-worker-2")
        db.refresh(job)
        assert job.status == "dead_letter"
        assert job.attempts >= 5

def test_expired_lease_auto_recovery():
    with Session(engine) as db:
        key = f"lease-recovery-{uuid.uuid4().hex}"
        job = enqueue_job(db, kind="custom.job", idempotency_key=key, payload={"action": "recover"})
        
        # Claim with a 1-second lease
        claimed = claim_next_job(db, worker_id="crashed-worker", lease_seconds=1)
        assert claimed is not None
        assert claimed.status == "running"

        # Manually expire the lease
        claimed.lease_until = utc_now() - timedelta(seconds=5)
        db.add(claimed)
        db.commit()

        # A new worker should be able to recover and claim the stale job
        recovered = claim_next_job(db, worker_id="healthy-worker", lease_seconds=60)
        assert recovered is not None
        assert recovered.id == job.id
        assert recovered.locked_by == "healthy-worker"
        assert recovered.attempts == 2

def test_worker_iteration_email_invitation(monkeypatch):
    sent = []
    def mock_send_email(email, subject, path, token):
        sent.append((email, subject, path, token))
    monkeypatch.setattr("app.modules.organizations.service.send_action_email", mock_send_email)
    
    with Session(engine) as db:
        key = f"test-email-job-{uuid.uuid4().hex}"
        job = enqueue_job(
            db,
            kind="email.invitation",
            idempotency_key=key,
            payload={
                "email": "invited.colleague@example.com",
                "subject": "Join workspace",
                "path": "invite/accept",
                "token": "tok123"
            }
        )
        assert job.status == "queued"
        
        processed_id = run_worker_iteration(db, worker_id="test-email-worker")
        assert processed_id == job.id
        
        db.refresh(job)
        assert job.status == "succeeded"
        assert len(sent) == 1
        assert sent[0][0] == "invited.colleague@example.com"
        assert sent[0][3] == "tok123"
