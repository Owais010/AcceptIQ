"""Comprehensive OWASP ASVS / Phase 2-16 security regression suite (isolated DB)."""

import io
import zipfile
import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core import config as app_config
from app.core.db import engine
from app.core.supabase import get_or_create_supabase_user
from app.core.url_safety import is_safe_http_display_url, validate_external_url
from app.modules.evidence.engine import evaluate_predicate_string
from app.modules.issues.jira import LiveJiraAdapter
from app.modules.requirements.parser import DocumentParserError, parse_document_content
from tests.conftest import sign_in


def test_database_health_monitor_auth_and_cache_headers(client: TestClient, monkeypatch):
    # Unconfigured secret returns 503 and exposes zero DB details
    monkeypatch.setattr(app_config.settings, "DB_HEALTH_MONITOR_SECRET", None)
    r_unconf = client.get("/api/v1/internal/database-health")
    assert r_unconf.status_code == 503
    assert "no-store" in r_unconf.headers.get("cache-control", "").lower()

    monitor_secret = "test-db-health-monitor-secret-64-chars-xyz123"
    monkeypatch.setattr(app_config.settings, "DB_HEALTH_MONITOR_SECRET", monitor_secret)

    # Missing header -> 401
    r_missing = client.get("/api/v1/internal/database-health")
    assert r_missing.status_code == 401

    # Query param credential strictly rejected -> 400
    r_query = client.get(f"/api/v1/internal/database-health?secret={monitor_secret}")
    assert r_query.status_code == 400

    # Invalid bearer token -> 403
    r_bad = client.get(
        "/api/v1/internal/database-health",
        headers={"Authorization": "Bearer wrong-monitor-token"},
    )
    assert r_bad.status_code == 403

    # Valid bearer token -> 204 with empty body and strict CDN/HTTP no-store headers
    r_ok = client.get(
        "/api/v1/internal/database-health",
        headers={"Authorization": f"Bearer {monitor_secret}"},
    )
    assert r_ok.status_code == 204
    assert r_ok.content == b""
    assert "no-store" in r_ok.headers.get("cache-control", "").lower()
    assert r_ok.headers.get("cdn-cache-control") == "no-store"
    assert r_ok.headers.get("vercel-cdn-cache-control") == "no-store"


def test_security_headers_and_strict_csp_enforced(client: TestClient):
    r = client.get("/api/v1/health/live")
    assert r.status_code == 200
    csp = r.headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "script-src 'self' 'unsafe-inline'" not in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"
    assert r.headers.get("referrer-policy") == "no-referrer"
    assert r.headers.get("cross-origin-opener-policy") == "same-origin"
    assert "no-store" in r.headers.get("cache-control", "").lower()


def test_ssrf_blocks_loopback_private_and_metadata_targets(client: TestClient, identities, monkeypatch):
    # Production staging_origin rejects HTTP, metadata IP, loopback, RFC1918
    monkeypatch.setattr(app_config.settings, "FASTAPI_ENV", "production")
    for bad in (
        "http://127.0.0.1:4173",
        "https://169.254.169.254",
        "https://10.0.0.5",
        "https://192.168.1.10",
        "https://metadata.google.internal",
    ):
        try:
            validate_external_url(bad, allow_http_local=False, allow_path=False, field_name="Staging origin")
            raise AssertionError(f"Expected SSRF rejection for {bad}")
        except Exception as exc:
            assert getattr(exc, "status_code", 0) == 422

    # LiveJiraAdapter rejects internal/metadata/HTTP URLs
    for bad_jira in ("http://127.0.0.1:8080", "https://169.254.169.254", "https://172.16.0.1"):
        try:
            LiveJiraAdapter(bad_jira, "jira@example.com", "token")
            raise AssertionError(f"Expected JIRA SSRF rejection for {bad_jira}")
        except Exception as exc:
            assert getattr(exc, "status_code", 0) == 422

    # Frontend external URL display helper blocks javascript:/data: XSS schemes
    assert is_safe_http_display_url("https://jira.example.com/browse/AIQ-1") is True
    assert is_safe_http_display_url("javascript:alert(1)") is False
    assert is_safe_http_display_url("data:text/html,<script>alert(1)</script>") is False


def test_predicate_evaluator_blocks_code_execution_and_private_names():
    assert evaluate_predicate_string("subtotal_minor == 120000", {"subtotal_minor": 120000}) is True
    assert evaluate_predicate_string("__class__ == 1", {"__class__": 1}) is False
    assert evaluate_predicate_string("_secret == 1", {"_secret": 1}) is False
    assert evaluate_predicate_string("x == __import__('os').system('id')", {"x": 1}) is False
    assert evaluate_predicate_string("x == (2 ** 99999999)", {"x": 1}) is False


def test_document_upload_rejects_spoofed_magic_and_zip_bombs(client: TestClient, identities):
    sign_in(client, identities, "admin")
    # Spoofed PDF extension with HTML payload
    try:
        parse_document_content("fake.pdf", b"<html><script>alert(1)</script></html>")
        raise AssertionError("Expected PDF signature rejection")
    except DocumentParserError as exc:
        assert "Invalid PDF signature" in str(exc)

    # Spoofed DOCX with non-ZIP bytes
    try:
        parse_document_content("fake.docx", b"not-a-zip")
        raise AssertionError("Expected DOCX ZIP signature rejection")
    except DocumentParserError as exc:
        assert "Invalid DOCX signature" in str(exc)

    # Zip-slip traversal entry inside DOCX archive
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../evil.xml", "<root/>")
    try:
        parse_document_content("traversal.docx", buf.getvalue())
        raise AssertionError("Expected DOCX zip-slip rejection")
    except DocumentParserError as exc:
        assert "unsafe entry path" in str(exc)

    # Multipart endpoint rejects disallowed extension (.svg) cleanly
    resp = client.post(
        f"/api/v1/projects/{identities['project']}/documents/upload",
        files={"file": ("xss.svg", b"<svg onload=alert(1)/>", "image/svg+xml")},
    )
    assert resp.status_code == 400


def test_supabase_account_linking_rejects_explicit_unverified_email():
    with Session(engine) as db:
        try:
            get_or_create_supabase_user(
                db,
                {
                    "sub": str(uuid.uuid4()),
                    "email": "admin@acceptiq.example",
                    "email_verified": False,
                },
            )
            raise AssertionError("Expected ValueError for unverified email linking")
        except ValueError as exc:
            assert "Verified email is required" in str(exc)


def test_evidence_artifact_blocks_svg_xss_and_magic_spoofing(client: TestClient, identities):
    # Create assignment & session for tester
    sign_in(client, identities, "tester")
    # Ensure SVG content-type/extension is blocked on upload_artifact via service helper
    from app.modules.evidence.service import _validate_and_persist_artifact
    from app.modules.evidence.models import ExecutionSession

    dummy_sess = ExecutionSession(
        assignment_id=uuid.uuid4(),
        tester_id=uuid.UUID(identities["tester"]["id"]),
        release_id=uuid.uuid4(),
        build_id="v1.0.0",
        token_hash="h",
    )
    with Session(engine) as db:
        for bad_name, bad_ct, bad_bytes in [
            ("payload.svg", "image/svg+xml", b"<svg onload=alert(1)/>"),
            ("evil.html", "text/html", b"<script>alert(1)</script>"),
            ("fake.png", "image/png", b"NOT_A_PNG_HEADER_AT_ALL"),
        ]:
            try:
                _validate_and_persist_artifact(db, dummy_sess, bad_name, bad_ct, bad_bytes)
                raise AssertionError(f"Expected rejection for {bad_name}")
            except Exception as exc:
                assert getattr(exc, "status_code", 0) == 400
