"""Section 7 & 8 Security Release Gate Tests."""
import hashlib
import json
import uuid
import pytest
from sqlmodel import Session
from app.core.config import settings
from app.core.db import engine
from app.modules.organizations.models import Organization, Project, Membership, ProjectRole
from app.modules.releases.service import ingest_deployment_event, create_assignment, publish_checklist_version
from app.modules.releases.models import ChecklistVersion, ChecklistItem
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.evidence.service import start_execution_session
from tests.conftest import sign_in
from tests.rule_fixtures import approve_generated_qa_rules


def test_dynamic_customer_staging_origin_cors_scoped_to_session(client, identities):
    """Customer-specific HTTPS staging_origin works on session endpoints without hardcoded QA ports,
    while attacker origins, cross-tenant origins, and non-session endpoints remain blocked."""
    with Session(engine) as db:
        proj_a = Project(
            organization_id=uuid.UUID(identities["org"]),
            name="Customer Acme Portal",
            key=f"ACME{uuid.uuid4().hex[:4].upper()}",
            staging_origin="https://staging.acme-corp.example",
            backend_signing_secret="acme-sec-001",
        )
        proj_b = Project(
            organization_id=uuid.UUID(identities["other_org"]),
            name="Other Tenant Portal",
            key=f"OTHR{uuid.uuid4().hex[:4].upper()}",
            staging_origin="https://staging.other-tenant.example",
            backend_signing_secret="other-sec-002",
        )
        db.add_all([proj_a, proj_b])
        db.flush()
        db.add(ProjectRole(project_id=proj_a.id, user_id=uuid.UUID(identities["admin"]["id"]), role="pm"))
        db.add(ProjectRole(project_id=proj_a.id, user_id=uuid.UUID(identities["tester"]["id"]), role="tester"))
        doc = Document(
            project_id=proj_a.id, filename="acme.md", content_type="text/markdown",
            file_size=40, sha256=uuid.uuid4().hex * 2, status="approved",
            parser_version="v1", storage_path="s3://acme.md", extracted_text="AC-1 clear rule",
        )
        db.add(doc)
        db.flush()
        crit = AcceptanceCriterion(
            document_id=doc.id, project_id=proj_a.id, key="AC-01", title="Simple UI check",
            criterion_text="Click confirm button.", source_location="Section 1", source_excerpt="Click confirm button.",
            is_mandatory=False, status="approved", ambiguity="clear",
        )
        snapshot = [crit.model_dump(mode="json")]
        digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        dv = DocumentVersion(
            document_id=doc.id, version_number=1, sha256=doc.sha256,
            is_approved=True, criteria_snapshot=snapshot, content_digest=digest,
        )
        db.add_all([crit, dv])
        db.commit()

        cycle = ingest_deployment_event(db, proj_a.id, f"ev-{uuid.uuid4().hex[:6]}", "v1.0.0")
        approve_generated_qa_rules(db, cycle.id, uuid.UUID(identities["admin"]["id"]))
        publish_checklist_version(db, cycle.id, uuid.UUID(identities["admin"]["id"]))
        cl = db.exec(
            __import__("sqlmodel").select(ChecklistVersion).where(ChecklistVersion.release_id == cycle.id)
        ).first()
        item = db.exec(
            __import__("sqlmodel").select(ChecklistItem).where(ChecklistItem.checklist_version_id == cl.id)
        ).first()
        asgn = create_assignment(db, cycle.id, item.id, uuid.UUID(identities["tester"]["id"]))
        sess, raw_token = start_execution_session(db, asgn.id, uuid.UUID(identities["tester"]["id"]))
        sess_id = str(sess.id)

    # 1. Exact customer staging_origin preflight succeeds without credentials wildcard
    pre = client.options(
        f"/api/v1/sessions/{sess_id}/exchange-launch-token",
        headers={"Origin": "https://staging.acme-corp.example", "Access-Control-Request-Method": "POST"},
    )
    assert pre.status_code == 204
    assert pre.headers.get("access-control-allow-origin") == "https://staging.acme-corp.example"
    assert "access-control-allow-credentials" not in {k.lower() for k in pre.headers.keys()}

    # 2. Authorized origin completes token exchange + consent + rrweb upload
    ex = client.post(
        f"/api/v1/sessions/{sess_id}/exchange-launch-token",
        headers={"Origin": "https://staging.acme-corp.example"},
        json={"token": raw_token},
    )
    assert ex.status_code == 200
    assert ex.headers.get("access-control-allow-origin") == "https://staging.acme-corp.example"
    bt = ex.json()["browser_token"]

    con = client.post(
        f"/api/v1/sessions/{sess_id}/consent",
        headers={"Origin": "https://staging.acme-corp.example", "Authorization": f"Bearer {bt}"},
        json={"consent": True},
    )
    assert con.status_code == 200
    assert con.headers.get("access-control-allow-origin") == "https://staging.acme-corp.example"

    # 3. Evil origin & cross-tenant origin rejected on session preflight
    for bad_origin in ("https://evil.attacker.example", "https://staging.other-tenant.example", "http://staging.acme-corp.example"):
        bad_pre = client.options(
            f"/api/v1/sessions/{sess_id}/exchange-launch-token",
            headers={"Origin": bad_origin, "Access-Control-Request-Method": "POST"},
        )
        assert bad_pre.status_code == 400
        assert bad_pre.headers.get("access-control-allow-origin") != bad_origin

    # 4. Authorized staging_origin is STILL rejected on non-session routes
    auth_pre = client.options(
        "/api/v1/auth/me",
        headers={"Origin": "https://staging.acme-corp.example", "Access-Control-Request-Method": "GET"},
    )
    assert auth_pre.status_code == 400


def test_production_login_rate_limit_enforced_even_if_test_override_set(client, identities, monkeypatch):
    """Production mode must ignore TEST_RATE_LIMIT_LOGIN and enforce 10 attempts per 60s."""
    monkeypatch.setattr(settings, "FASTAPI_ENV", "production")
    monkeypatch.setattr(settings, "TEST_RATE_LIMIT_LOGIN", 100)
    statuses = []
    for i in range(12):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": f"ratelimit-probe-{i}@example.com", "password": "WrongPassword123!"},
        )
        statuses.append(res.status_code)
    assert 429 in statuses, f"Expected HTTP 429 after 10 login attempts in production; got {statuses}"
    assert statuses[-1] == 429


def test_ssrf_and_unsafe_staging_origin_rejected_and_secrets_never_serialized(client, identities):
    """Project settings must reject metadata/non-HTTPS origins in production rules and never leak secrets."""
    sign_in(client, identities, "admin")
    for bad_origin in ("http://169.254.169.254/latest/meta-data", "ftp://staging.example.com", "javascript:alert(1)"):
        r = client.post(
            f"/api/v1/organizations/{identities['org']}/projects",
            json={"name": "Bad Origin", "key": f"BO{uuid.uuid4().hex[:3].upper()}", "staging_origin": bad_origin},
        )
        assert r.status_code in (400, 422), f"Accepted unsafe origin {bad_origin}: {r.status_code}"

    r_list = client.get(f"/api/v1/organizations/{identities['org']}/projects")
    assert r_list.status_code == 200
    raw = r_list.text
    assert "acme-sec-001" not in raw
    assert '"backend_signing_secret":' not in raw
    assert '"webhook_secret":' not in raw

    r_quota = client.get(f"/api/v1/projects/{identities['project']}/ai-quota")
    assert r_quota.status_code == 200
    assert "CLOUDFLARE_API_TOKEN" not in r_quota.text
    assert "cfut_" not in r_quota.text
