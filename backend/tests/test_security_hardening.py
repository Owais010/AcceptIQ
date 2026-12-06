import os
import uuid
import pytest
from pathlib import Path
from sqlmodel import Session, select
from fastapi.testclient import TestClient

from app.core.db import engine
from app.models import User
from app.modules.organizations.models import Organization, Project, ProjectRole
from app.modules.requirements.parser import parse_document_content
from tests.conftest import sign_in

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"

def test_prompt_injection_detection_in_brd():
    content = (FIXTURES_DIR / "ambiguous_brd.md").read_bytes()
    parsed = parse_document_content("ambiguous_brd.md", content)
    assert len(parsed["security_flags"]) > 0
    flags_text = " ".join(parsed["security_flags"])
    assert "Prompt injection" in flags_text or "untrusted instruction" in flags_text

def test_csrf_protection_enforcement(client, identities):
    sign_in(client, identities, "admin")
    # Tamper with or strip CSRF header
    bad_headers = {"X-CSRF-Token": "invalid_fake_token_value"}
    resp = client.post(
        f"/api/v1/organizations/{identities['org']}/projects",
        headers=bad_headers,
        json={"name": "Hacked Project", "key": "HACK", "staging_origin": "http://localhost:4173"}
    )
    assert resp.status_code == 403
    assert "CSRF verification failed" in resp.text

def test_cross_tenant_isolation_strictness(client, identities):
    # Admin of Org A tries to access project in Org B
    sign_in(client, identities, "admin")
    resp = client.get(f"/api/v1/projects/{identities['private']}/documents")
    assert resp.status_code == 404

def test_unauthorized_user_cannot_sign_off_release(client, identities):
    # Tester cannot sign off release
    sign_in(client, identities, "tester")
    resp = client.post(
        f"/api/v1/releases/{uuid.uuid4()}/sign-off",
        json={"statement": "Unauthorized tester trying to approve"}
    )
    assert resp.status_code in (403, 404)

def test_origin_header_validation_enforcement(client, identities):
    sign_in(client, identities, "admin")
    evil_headers = {
        "Origin": "https://malicious-attacker-site.com",
        "X-CSRF-Token": client.headers.get("x-csrf-token", "")
    }
    resp = client.post(
        f"/api/v1/organizations/{identities['org']}/projects",
        headers=evil_headers,
        json={"name": "Attacker Project", "key": "ATTK", "staging_origin": "http://localhost:4173"}
    )
    assert resp.status_code == 403
    assert "Origin" in resp.text and "not allowed" in resp.text
