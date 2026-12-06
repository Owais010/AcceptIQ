from pathlib import Path
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.db import engine
from app.core.security import get_password_hash
from app.main import app
from app.models import User
from app.modules.organizations.models import Membership, Organization
from app.modules.support import routes as support_routes


def _create_user(email: str, password: str, full_name: str, is_superuser: bool = False) -> str:
    with Session(engine) as db:
        u = User(
            email=email,
            full_name=full_name,
            hashed_password=get_password_hash(password),
            is_active=True,
            is_superuser=is_superuser,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        org = Organization(name=f"{full_name} Org", owner_id=u.id)
        db.add(org)
        db.commit()
        db.refresh(org)
        db.add(Membership(organization_id=org.id, user_id=u.id, is_admin=True, active=True))
        db.commit()
        return email


def _sign_in(client: TestClient, email: str, password: str) -> str:
    res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return client.cookies.get("acceptiq_csrf", "")


def test_support_inquiry_authorization_and_idor_blocked(monkeypatch, tmp_path: Path):
    log_file = tmp_path / "support_inquiries.jsonl"
    monkeypatch.setattr(support_routes, "_get_support_log_path", lambda: log_file)

    user_a_email = _create_user("user.a@org-alpha.example", "StrongPassA123!", "User Alpha", is_superuser=False)
    user_b_email = _create_user("admin.b@org-beta.example", "StrongPassB123!", "Admin Beta", is_superuser=False)
    support_email = _create_user("support@acceptiq.example", "StrongSupport123!", "Support Admin", is_superuser=True)

    # 1. Anonymous visitor submits inquiry on public Contact page
    anon_client = TestClient(app)
    anon_res = anon_client.post(
        "/api/v1/support/inquiries",
        json={
            "name": "Public Visitor",
            "email": "visitor@example.com",
            "topic": "Setup",
            "message": "Need help configuring SMTP delivery for testing.",
        },
    )
    assert anon_res.status_code == 200
    anon_ticket = anon_res.json()["ticket_number"]
    assert "ip" not in anon_res.json()
    assert "email" not in anon_res.json()

    # 2. Unauthenticated user cannot retrieve inquiries (401)
    assert anon_client.get(f"/api/v1/support/inquiries/{anon_ticket}").status_code == 401

    # 3. Authenticated User A submits inquiry -> User A can retrieve their own redacted inquiry
    client_a = TestClient(app)
    csrf_a = _sign_in(client_a, user_a_email, "StrongPassA123!")
    res_a = client_a.post(
        "/api/v1/support/inquiries",
        headers={"X-CSRF-Token": csrf_a},
        json={
            "name": "User Alpha",
            "email": user_a_email,
            "topic": "Billing",
            "message": "Question about synthetic workspace configuration.",
        },
    )
    assert res_a.status_code == 200
    ticket_a = res_a.json()["ticket_number"]

    own_get = client_a.get(f"/api/v1/support/inquiries/{ticket_a}")
    assert own_get.status_code == 200
    body_a = own_get.json()
    assert body_a["ticket_number"] == ticket_a
    assert body_a["message"] == "Question about synthetic workspace configuration."
    assert "ip" not in body_a
    assert "email" not in body_a
    assert "submitted_by_user_id" not in body_a

    # 4. User A cannot retrieve anonymous visitor's ticket or guessed ticket numbers (uniform 403)
    assert client_a.get(f"/api/v1/support/inquiries/{anon_ticket}").status_code == 403
    assert client_a.get("/api/v1/support/inquiries/AIQ-202612-999999").status_code == 403
    assert client_a.get("/api/v1/support/inquiries/invalid-format").status_code == 403

    # 5. Cross-organization admin (User B) cannot retrieve User A's ticket (IDOR blocked -> 403)
    client_b = TestClient(app)
    _sign_in(client_b, user_b_email, "StrongPassB123!")
    assert client_b.get(f"/api/v1/support/inquiries/{ticket_a}").status_code == 403
    assert client_b.get(f"/api/v1/support/inquiries/{anon_ticket}").status_code == 403

    # 6. Authorized platform support admin (is_superuser=True) can inspect any valid ticket, still redacted
    client_sup = TestClient(app)
    _sign_in(client_sup, support_email, "StrongSupport123!")
    sup_get_a = client_sup.get(f"/api/v1/support/inquiries/{ticket_a}")
    assert sup_get_a.status_code == 200
    assert "ip" not in sup_get_a.json()
    assert client_sup.get("/api/v1/support/inquiries/AIQ-202612-999999").status_code == 404
