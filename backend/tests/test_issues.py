import uuid
from datetime import datetime, timezone, timedelta
import pytest
from sqlmodel import Session, select
from fastapi.testclient import TestClient

from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Organization, Project
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment, JobOutbox, utc_now
from app.modules.issues.models import IssueRecord, ReminderDispatch
from app.modules.issues.service import (
    create_issue,
    sync_issue_to_jira,
    process_jira_outbox,
    check_and_dispatch_reminders
)
from app.modules.issues.jira import SandboxJiraAdapter, JiraAdapter

@pytest.fixture
def issues_setup():
    with Session(engine) as db:
        user = User(email="qa-lead@shopflow.dev", hashed_password="pw", full_name="QA Lead", is_active=True)
        db.add(user)
        db.commit()
        db.refresh(user)

        org = Organization(name="ShopFlow Corp", slug="shopflow-corp", created_by_id=user.id)
        db.add(org)
        db.commit()
        db.refresh(org)

        project = Project(
            name="ShopFlow Main",
            key="SHOP",
            staging_origin="http://localhost:4173",
            organization_id=org.id
        )
        db.add(project)
        db.commit()
        db.refresh(project)

        # Release with deadline in 3 hours (qualifies for 4h tier)
        now = utc_now()
        cycle = ReleaseCycle(
            project_id=project.id,
            build_id="v1.0.0-build.101",
            commit_sha="abcd1234abcd",
            event_id="deploy-issue-001",
            status="active",
            deadline=now + timedelta(hours=3)
        )
        db.add(cycle)
        db.commit()
        db.refresh(cycle)

        ver = ChecklistVersion(release_id=cycle.id, is_published=True)
        db.add(ver)
        db.commit()
        db.refresh(ver)

        item = ChecklistItem(
            checklist_version_id=ver.id,
            criterion_key="AC-05",
            title="Free delivery on orders above INR 1,000",
            expected_outcome="delivery_fee == 0 when subtotal >= 100000",
            min_assurance_level="L4"
        )
        db.add(item)
        db.commit()
        db.refresh(item)

        assignment = Assignment(
            release_id=cycle.id,
            item_id=item.id,
            tester_id=user.id,
            status="failed",
            notes="Delivery fee charged despite order exceeding 1,000 INR"
        )
        db.add(assignment)
        db.commit()
        db.refresh(assignment)

        return {
            "user_id": user.id,
            "project_id": project.id,
            "cycle_id": cycle.id,
            "item_id": item.id,
            "assignment_id": assignment.id
        }

def test_create_issue_and_outbox_queue(issues_setup):
    with Session(engine) as db:
        issue = create_issue(
            db=db,
            release_id=issues_setup["cycle_id"],
            reporter_id=issues_setup["user_id"],
            title="Delivery fee incorrectly calculated for qualifying orders",
            description="AC-05 failed: Order total was 1,200 INR but 49 INR shipping fee was applied.",
            severity="critical",
            item_id=issues_setup["item_id"],
            assignment_id=issues_setup["assignment_id"]
        )
        assert issue.id is not None
        assert issue.status == "open"
        assert issue.severity == "critical"

        # Verify durable outbox job was queued
        outbox_job = db.exec(
            select(JobOutbox)
            .where(JobOutbox.kind == "jira.sync")
            .where(JobOutbox.idempotency_key == f"jira:sync:{issue.id}")
        ).first()
        assert outbox_job is not None
        assert outbox_job.status == "queued"
        assert outbox_job.payload["issue_id"] == str(issue.id)

def test_jira_sync_sandbox_adapter(issues_setup):
    with Session(engine) as db:
        issue = create_issue(
            db=db,
            release_id=issues_setup["cycle_id"],
            reporter_id=issues_setup["user_id"],
            title="Promotional discount SAVE10 ignored at checkout",
            description="Coupon code gave invalid discount error.",
            severity="major"
        )
        issue_id = issue.id

    with Session(engine) as db:
        # Run durable outbox processor
        processed = process_jira_outbox(db, limit=5, adapter=SandboxJiraAdapter())
        assert processed >= 1

        # Check updated issue
        synced_issue = db.get(IssueRecord, issue_id)
        assert synced_issue.status == "synced"
        assert synced_issue.external_key is not None
        assert "SHOP-" in synced_issue.external_key
        assert synced_issue.external_url is not None
        assert synced_issue.sync_metadata.get("is_simulated") is True

        # Check outbox job completed
        job = db.exec(
            select(JobOutbox)
            .where(JobOutbox.idempotency_key == f"jira:sync:{issue_id}")
        ).first()
        assert job.status == "succeeded"

def test_jira_sync_failure_handling(issues_setup):
    class FailingJiraAdapter(JiraAdapter):
        def create_issue(self, *args, **kwargs):
            raise RuntimeError("Jira API returned 503 Service Unavailable")

    with Session(engine) as db:
        issue = create_issue(
            db=db,
            release_id=issues_setup["cycle_id"],
            reporter_id=issues_setup["user_id"],
            title="Session timeout occurs unexpectedly",
            description="User was logged out during active checkout."
        )
        issue_id = issue.id

    with Session(engine) as db:
        process_jira_outbox(db, limit=5, adapter=FailingJiraAdapter())

        failed_issue = db.get(IssueRecord, issue_id)
        assert failed_issue.status == "sync_failed"
        assert "503 Service Unavailable" in failed_issue.last_sync_error
        assert failed_issue.sync_attempts == 1

def test_reminder_evaluation_and_deduplication(issues_setup):
    with Session(engine) as db:
        # 1. Trigger reminders
        dispatched_1 = check_and_dispatch_reminders(db, release_id=issues_setup["cycle_id"])
        assert len(dispatched_1) == 1
        assert dispatched_1[0]["tier"] == "4h"

        # Verify record in ReminderDispatch table
        records = db.exec(
            select(ReminderDispatch)
            .where(ReminderDispatch.release_id == issues_setup["cycle_id"])
        ).all()
        assert len(records) == 1
        assert records[0].tier == "4h"

        # 2. Trigger again: deduplication must suppress second dispatch
        dispatched_2 = check_and_dispatch_reminders(db, release_id=issues_setup["cycle_id"])
        assert len(dispatched_2) == 0  # Deduplicated!
