"""
AcceptIQ v1.2.2 Final Corrections & Regression Verification Suite

Verifies:
1. AC-05 verification predicate validates both subtotal threshold and delivery fee (below, equal, above INR 1,000).
2. ShopFlow build switching is restricted to authorized demonstration administrators.
3. ShopFlow cancel_order strictly uses server-controlled build ID, never trusting client input.
4. L3 scenario requires explicit approved verification rule; unactivated rules reject session.
5. Unrelated browser interactions cannot independently qualify for L3 assurance.
"""

import uuid
import pytest
from datetime import datetime
from fastapi.testclient import TestClient

from app.modules.evidence.engine import evaluate_predicate_string, evaluate_session_evidence
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, utc_now

# Import demo-app FastAPI app
import sys
from pathlib import Path
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR / "demo-app") not in sys.path:
    sys.path.insert(0, str(ROOT_DIR / "demo-app"))

import main as shopflow_app


def test_ac05_predicate_below_equal_above_threshold():
    predicate = "(subtotal_minor > 100000 AND delivery_fee_minor == 0) OR (subtotal_minor <= 100000 AND delivery_fee_minor == 8000)"

    # 1. Below INR 1,000 (e.g. subtotal = 80000 / INR 800)
    # Correct behavior: delivery fee must be INR 80 (8000 paise)
    assert evaluate_predicate_string(predicate, {"subtotal_minor": 80000, "delivery_fee_minor": 8000}) is True
    # Defect: delivery fee waived prematurely
    assert evaluate_predicate_string(predicate, {"subtotal_minor": 80000, "delivery_fee_minor": 0}) is False
    # Defect: incorrect delivery fee charged
    assert evaluate_predicate_string(predicate, {"subtotal_minor": 80000, "delivery_fee_minor": 5000}) is False

    # 2. Equal to INR 1,000 (subtotal = 100000 / INR 1,000.00)
    # AC-05 requirement: strictly greater than INR 1,000; equal must incur INR 80 standard fee
    assert evaluate_predicate_string(predicate, {"subtotal_minor": 100000, "delivery_fee_minor": 8000}) is True
    # Defect: delivery fee 0 at equal boundary (violates strict inequality)
    assert evaluate_predicate_string(predicate, {"subtotal_minor": 100000, "delivery_fee_minor": 0}) is False

    # 3. Above INR 1,000 (e.g. subtotal = 100100 / INR 1,001.00 & 120000 / INR 1,200.00)
    # Correct behavior: delivery fee must be FREE (0 paise)
    assert evaluate_predicate_string(predicate, {"subtotal_minor": 100100, "delivery_fee_minor": 0}) is True
    assert evaluate_predicate_string(predicate, {"subtotal_minor": 120000, "delivery_fee_minor": 0}) is True
    # Defect: delivery fee charged when subtotal > INR 1,000 (buggy build v1.0.0 behavior)
    assert evaluate_predicate_string(predicate, {"subtotal_minor": 120000, "delivery_fee_minor": 8000}) is False


def test_shopflow_build_switching_restricted_to_admin():
    client = TestClient(shopflow_app.app)
    admin_key = shopflow_app.SHOPFLOW_ADMIN_KEY or shopflow_app.ACCEPTIQ_BACKEND_SECRET or "test_secret"
    shopflow_app.SHOPFLOW_ADMIN_KEY = admin_key

    # 1. Unauthenticated build switch -> 403 Forbidden
    resp_unauth = client.post("/api/build?build_id=v2.0.0")
    assert resp_unauth.status_code == 403
    assert "Forbidden" in resp_unauth.json().get("detail", "")

    # 2. Invalid credentials -> 403 Forbidden
    resp_invalid = client.post("/api/build?build_id=v2.0.0", headers={"X-Admin-Key": "wrong_key_12345"})
    assert resp_invalid.status_code == 403

    # 3. Valid X-Admin-Key -> 200 OK
    resp_ok = client.post("/api/build?build_id=v2.0.0", headers={"X-Admin-Key": admin_key})
    assert resp_ok.status_code == 200
    assert resp_ok.json()["current_build"] == "v2.0.0"

    # 4. Valid Authorization Bearer header -> 200 OK
    resp_bearer = client.post("/api/build?build_id=v1.0.0", headers={"Authorization": f"Bearer {admin_key}"})
    assert resp_bearer.status_code == 200
    assert resp_bearer.json()["current_build"] == "v1.0.0"


def test_shopflow_cancel_order_uses_server_controlled_build_id(monkeypatch):
    client = TestClient(shopflow_app.app)
    shopflow_app.current_build = "v2.0.0"

    # Seed an order to cancel
    calc = client.post("/api/cart/calculate", json={"items": [{"product_id": "prod-1", "quantity": 1}]}).json()
    order = client.post("/api/orders/checkout", json={
        "items": [{"product_id": "prod-1", "quantity": 1}],
        "customer_email": "test.cancel@example.com",
        "shipping_address": "456 Test Road"
    }).json()

    order_id = order["order_id"]

    captured_events = []
    def mock_emit(session_id, event_type, build_id, attrs, operation_id="", *args, **kwargs):
        captured_events.append({"event_type": event_type, "build_id": build_id})

    monkeypatch.setattr(shopflow_app, "emit_acceptiq_outcome", mock_emit)

    # Client tries to inject build_id = "v9.9.9"
    resp = client.post(f"/api/orders/{order_id}/cancel", json={
        "session_id": "sess-cancel-test",
        "build_id": "v9.9.9"
    })
    assert resp.status_code == 200

    # Ensure all emitted backend events used server's current_build ("v2.0.0"), never "v9.9.9"
    assert len(captured_events) >= 1
    for evt in captured_events:
        assert evt["build_id"] == "v2.0.0"


def test_l3_unapproved_heuristic_rule_rejected():
    session = ExecutionSession(
        id=uuid.uuid4(),
        assignment_id=uuid.uuid4(),
        tester_id=uuid.uuid4(),
        release_id=uuid.uuid4(),
        build_id="v2.0.0",
        token_hash="h",
        consent_given=True,
        status="active",
        achieved_assurance_level="none",
        verification_status="no_evidence"
    )

    unapproved_rule = {
        "event": "retail.interaction_completed",
        "is_heuristic_rule": True,
        "requires_ba_review": True,
        "activated": False
    }

    events = [
        EvidenceEvent(
            id=uuid.uuid4(),
            session_id=session.id,
            source="browser_rrweb",
            event_type="rrweb.batch_recorded",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"events": [
                {"type": 4, "data": {"href": "/cart"}, "timestamp": 100},
                {"type": 2, "data": {"node": {"type": 0, "id": 1, "childNodes": [{"type": 2, "id": 2, "tagName": "html"}]}}, "timestamp": 200},
            ]},
            hash="h0"
        ),
        EvidenceEvent(
            id=uuid.uuid4(),
            session_id=session.id,
            source="browser_sdk",
            event_type="click",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "click", "selector": "#cart-btn", "path": "/cart"},
            hash="h1"
        ),
        EvidenceEvent(
            id=uuid.uuid4(),
            session_id=session.id,
            source="browser_sdk",
            event_type="input",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "input", "selector": "#qty-input", "value": "2"},
            hash="h2"
        ),
        EvidenceEvent(
            id=uuid.uuid4(),
            session_id=session.id,
            source="browser_sdk",
            event_type="retail.interaction_completed",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "retail.interaction_completed", "selector": "#checkout-btn", "path": "/checkout"},
            hash="h3"
        )
    ]

    # Unactivated rule -> rejected
    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule=unapproved_rule,
        events=events,
        artifacts=[]
    )
    assert status == "insufficient"
    assert "requires Business Analyst review and activation" in reason

    # Activated rule -> verified
    approved_rule = dict(unapproved_rule)
    approved_rule["activated"] = True
    achieved_app, status_app, _ = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule=approved_rule,
        events=events,
        artifacts=[]
    )
    assert status_app == "verified"
    assert achieved_app == "L3"


def test_l3_unrelated_browser_interactions_rejected():
    session = ExecutionSession(
        id=uuid.uuid4(),
        assignment_id=uuid.uuid4(),
        tester_id=uuid.uuid4(),
        release_id=uuid.uuid4(),
        build_id="v2.0.0",
        token_hash="h",
        consent_given=True,
        status="active",
        achieved_assurance_level="none",
        verification_status="no_evidence"
    )

    catalog_rule = {
        "event": "catalog.interaction_completed",
        "is_heuristic_rule": True,
        "requires_ba_review": True,
        "activated": True
    }

    # Browser interactions completely unrelated to catalog rule (clicking footer, privacy, terms)
    unrelated_events = [
        EvidenceEvent(
            id=uuid.uuid4(),
            session_id=session.id,
            source="browser_sdk",
            event_type="click",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "click", "selector": "#footer-terms", "path": "/terms"},
            hash="h1"
        ),
        EvidenceEvent(
            id=uuid.uuid4(),
            session_id=session.id,
            source="browser_sdk",
            event_type="click",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "click", "selector": "#footer-privacy", "path": "/privacy"},
            hash="h2"
        ),
        EvidenceEvent(
            id=uuid.uuid4(),
            session_id=session.id,
            source="browser_sdk",
            event_type="click",
            trust_tier="browser_untrusted",
            occurred_at=utc_now(),
            payload={"action": "click", "selector": "#footer-about", "path": "/about"},
            hash="h3"
        )
    ]

    achieved, status, reason = evaluate_session_evidence(
        session=session,
        min_required_level="L3",
        verification_rule=catalog_rule,
        events=unrelated_events,
        artifacts=[]
    )
    assert status == "insufficient"
    assert "unrelated to required rule event" in reason
