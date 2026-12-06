import importlib
import sys
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings, settings
from app.core.storage import storage
from app.main import _build_cors_origins, app
from app.modules.evidence.models import EvidenceArtifact
from app.modules.evidence.service import read_verified_artifact


def test_vercel_entrypoint_exports_fastapi_app():
    repo_root = str(Path(__file__).resolve().parents[2])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    mod = importlib.import_module("api.index")
    assert hasattr(mod, "app")
    assert mod.app is app


def test_vercel_settings_uses_temp_storage_and_derives_preview_origin(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_BRANCH_URL", "acceptiq-git-deployment-vercel.vercel.app")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///test_vercel_settings.db")
    monkeypatch.setenv("SECRET_KEY", "a" * 32)
    monkeypatch.delenv("FRONTEND_HOST", raising=False)
    monkeypatch.delenv("STORAGE_ROOT", raising=False)

    s = Settings(_env_file=None)
    assert s.IS_SERVERLESS is True
    assert s.FRONTEND_HOST == "https://acceptiq-git-deployment-vercel.vercel.app"
    assert "acceptiq-storage" in str(s.storage_path)
    assert s.storage_path.exists()
    assert s.get_ssl_ca_path() is not None


def test_vercel_cors_includes_dynamic_preview_hosts(monkeypatch):
    monkeypatch.setenv("VERCEL_URL", "acceptiq-preview-123.vercel.app")
    origins = _build_cors_origins()
    assert "https://acceptiq-preview-123.vercel.app" in origins


def test_cron_outbox_auth_enforcement(monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(settings, "CRON_SECRET", "super-secret-cron-token-2026")
    unauth = client.get("/api/v1/internal/cron/outbox")
    assert unauth.status_code == 401

    wrong = client.get("/api/v1/internal/cron/outbox", headers={"Authorization": "Bearer wrong"})
    assert wrong.status_code == 401

    ok = client.get("/api/v1/internal/cron/outbox", headers={"Authorization": "Bearer super-secret-cron-token-2026"})
    assert ok.status_code == 200
    assert ok.json()["status"] == "ok"


def test_read_verified_artifact_supports_supabase_uri(monkeypatch):
    payload = b"verified-png-bytes-payload"
    import hashlib
    artifact = EvidenceArtifact(
        session_id=uuid.uuid4(),
        filename="shot.png",
        content_type="image/png",
        file_size=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
        storage_path="supabase://acceptiq-evidence/org/proj/session/shot.png",
    )
    monkeypatch.setattr(storage, "download_file", lambda p: (payload, "image/png"))
    assert read_verified_artifact(artifact) == payload


def test_claim_specific_job_and_signed_upload_helper(monkeypatch, clean_database):
    from sqlmodel import Session, select
    from app.core.db import engine
    from app.modules.releases.queue import enqueue_job
    from app.worker import run_specific_job
    import app.worker as worker_mod

    with Session(engine) as db:
        first = enqueue_job(db, "jira.sync", f"first:{uuid.uuid4()}", {"issue_id": str(uuid.uuid4())})
        target = enqueue_job(db, "jira.sync", f"target:{uuid.uuid4()}", {"issue_id": str(uuid.uuid4())})
        seen = []
        monkeypatch.setattr(worker_mod, "process_single_job", lambda _db, job: seen.append(job.id) or True)

        claimed = run_specific_job(db, target.id, worker_id="test-specific", lease_seconds=60)
        assert claimed == target.id
        assert seen == [target.id]
        db.refresh(first)
        db.refresh(target)
        assert first.status == "queued"
        assert target.status == "succeeded"


def test_vercel_production_prefers_production_url_and_origin_check(monkeypatch):
    from fastapi import Request
    from app.modules.organizations.service import check_origin, get_allowed_origins

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "acceptiq-app.vercel.app")
    monkeypatch.setenv("VERCEL_URL", "acceptiq-ephemeral-123.vercel.app")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///test_vercel_prod.db")
    monkeypatch.setenv("SECRET_KEY", "a" * 32)
    monkeypatch.delenv("FRONTEND_HOST", raising=False)

    s = Settings(_env_file=None)
    assert s.FRONTEND_HOST == "https://acceptiq-app.vercel.app"

    monkeypatch.setattr(settings, "ADDITIONAL_ALLOWED_ORIGINS", "https://acceptiq-eight.vercel.app")
    origins = get_allowed_origins(include_dev_defaults=False)
    assert "https://acceptiq-app.vercel.app" in origins
    assert "https://acceptiq-eight.vercel.app" in origins

    scope = {"type": "http", "headers": [(b"origin", b"https://acceptiq-eight.vercel.app")]}
    check_origin(Request(scope))


def test_supabase_recovery_jwt_reset_is_single_use_and_revokes_sessions(monkeypatch, clean_database):
    from sqlmodel import Session, select
    from app.core.db import engine
    from app.models import User
    from app.modules.organizations.models import WebSession
    from app.modules.organizations.service import digest, new_session
    import app.modules.organizations.routes as org_routes

    uid = uuid.uuid4()
    email = f"suparecover-{uid.hex[:6]}@example.com"
    with Session(engine) as db:
        u = User(email=email, full_name="Recovery User", supabase_uid=str(uid), is_active=True)
        db.add(u)
        db.flush()
        tok, _ = new_session(db, u)
        db.commit()

    updated = []
    jwt_tok = "supa-rec-jwt-" + ("a" * 40)
    monkeypatch.setattr(settings, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "service-role-test")
    monkeypatch.setattr(org_routes, "verify_supabase_token", lambda t: {"sub": str(uid), "email": email} if t == jwt_tok else None)
    monkeypatch.setattr(org_routes, "supabase_admin_update_password", lambda suid, pw: updated.append((suid, pw)))

    client = TestClient(app)
    r1 = client.post("/api/v1/auth/reset", json={"token": jwt_tok, "password": "NewStrongPassword123"})
    assert r1.status_code == 200
    assert updated == [(str(uid), "NewStrongPassword123")]

    with Session(engine) as db:
        ws = db.exec(select(WebSession).where(WebSession.token_hash == digest(tok))).first()
        assert ws and ws.revoked is True

    # Reusing the same Supabase recovery JWT is rejected
    r2 = client.post("/api/v1/auth/reset", json={"token": jwt_tok, "password": "AnotherPassword123"})
    assert r2.status_code == 422


def test_supabase_invite_jwt_acceptance_flow(monkeypatch, clean_database):
    from datetime import timedelta
    from sqlmodel import Session, select
    from app.core.db import engine
    from app.models import User
    from app.modules.organizations.models import ActionToken, Membership, Organization, Project, ProjectRole, now
    from app.modules.organizations.service import digest
    import app.modules.organizations.routes as org_routes

    invitee_uid = uuid.uuid4()
    invitee_email = f"supainvite-{invitee_uid.hex[:6]}@example.com"
    with Session(engine) as db:
        owner = User(email=f"owner-{invitee_uid.hex[:6]}@example.com", full_name="Org Owner", is_active=True)
        db.add(owner)
        db.flush()
        org = Organization(name="Invite Org", owner_id=owner.id)
        db.add(org)
        db.flush()
        proj = Project(organization_id=org.id, name="Portal", key="PORT")
        db.add(proj)
        db.flush()
        db.add(ActionToken(
            token_hash=digest("raw-action-token-" + "x" * 32),
            kind="invite",
            email=invitee_email,
            organization_id=org.id,
            project_id=proj.id,
            roles=["tester"],
            expires_at=now() + timedelta(days=1),
            consumed=False,
        ))
        db.commit()

    updated = []
    invite_jwt = "supa-inv-jwt-" + ("b" * 40)
    monkeypatch.setattr(settings, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "service-role-test")
    monkeypatch.setattr(org_routes, "verify_supabase_token", lambda t: {"sub": str(invitee_uid), "email": invitee_email} if t == invite_jwt else None)
    monkeypatch.setattr(org_routes, "supabase_admin_update_password", lambda suid, pw: updated.append((suid, pw)))

    client = TestClient(app)
    r_det = client.get("/api/v1/auth/invitation-details", params={"token": invite_jwt})
    assert r_det.status_code == 200
    assert r_det.json()["email"] == invitee_email
    assert r_det.json()["roles"] == ["tester"]

    r_acc = client.post("/api/v1/auth/accept-invite", json={"token": invite_jwt, "password": "InvitedPassword123!", "full_name": "Invited Tester"})
    assert r_acc.status_code == 200
    assert updated == [(str(invitee_uid), "InvitedPassword123!")]

    # Second use is rejected cleanly
    assert client.post("/api/v1/auth/accept-invite", json={"token": invite_jwt, "password": "InvitedPassword123!", "full_name": "Invited Tester"}).status_code == 422

    with Session(engine) as db:
        u = db.exec(select(User).where(User.email == invitee_email)).first()
        assert u is not None and u.supabase_uid == str(invitee_uid)
        assert db.exec(select(Membership).where(Membership.user_id == u.id)).first() is not None
        assert db.exec(select(ProjectRole).where(ProjectRole.user_id == u.id, ProjectRole.role == "tester")).first() is not None
