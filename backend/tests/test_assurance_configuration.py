"""Regression tests for configurable assurance tiers, policy minimums, L3 verification, and anti-bypass guarantees."""
import uuid
from sqlmodel import Session, select

from app.core.db import engine
from app.core.security import get_password_hash
from app.models import User
from app.modules.organizations.models import AuditEvent, Membership, Project, ProjectRole
from app.modules.evidence.engine import evaluate_session_evidence
from app.modules.evidence.models import EvidenceEvent, ExecutionSession, utc_now
from tests.conftest import sign_in


VALID_RRWEB_EVENTS = [
    {"type": 4, "data": {"href": "https://shopflow.example.com/"}, "timestamp": 1000},
    {"type": 2, "data": {"node": {"type": 0, "id": 1, "childNodes": [{"type": 2, "id": 2, "tagName": "html"}]}}, "timestamp": 1100},
]


def _login_user(client, email, password):
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    client.headers["x-csrf-token"] = client.cookies.get("acceptiq_csrf")


def _setup_project_and_draft_release(client, identities):
    """Create a multi-role project, approve a BRD with mandatory L4 & optional criteria, and register a release."""
    sign_in(client, identities, "admin")
    org_id = identities["org"]
    proj_id = identities["project"]

    with Session(engine) as db:
        project = db.get(Project, uuid.UUID(proj_id))
        project.backend_signing_secret = "qa-assurance-signing-secret"
        db.add(project)

        pm_user = User(email=f"pm-{uuid.uuid4().hex[:6]}@example.com", hashed_password=get_password_hash("Password123!"), full_name="PM Only")
        ba_user = User(email=f"ba-{uuid.uuid4().hex[:6]}@example.com", hashed_password=get_password_hash("Password123!"), full_name="BA Only")
        db.add_all([pm_user, ba_user])
        db.flush()
        db.add_all([
            Membership(organization_id=uuid.UUID(org_id), user_id=pm_user.id, is_admin=False, active=True),
            Membership(organization_id=uuid.UUID(org_id), user_id=ba_user.id, is_admin=False, active=True),
            ProjectRole(project_id=uuid.UUID(proj_id), user_id=pm_user.id, role="pm"),
            ProjectRole(project_id=uuid.UUID(proj_id), user_id=ba_user.id, role="ba"),
        ])
        db.commit()
        pm_email = pm_user.email
        ba_email = ba_user.email

    brd = (
        "# Checkout BRD\n\n"
        "### BR-01 — Cart Subtotal Calculation (Mandatory)\n"
        "The system MUST calculate cart subtotal accurately for all added items.\n\n"
        "### BR-02 — Delivery Fee Waiver (Mandatory)\n"
        "Free delivery applies strictly when eligible subtotal > INR 1,000, else INR 80 delivery fee.\n\n"
        "### BR-03 — Checkout Copy Clarity (Optional)\n"
        "The checkout page SHOULD display helpful guidance for reviewers.\n"
    ).encode()

    up = client.post(
        f"/api/v1/projects/{proj_id}/documents/upload",
        files={"file": ("checkout_brd.md", brd, "text/markdown")},
    )
    assert up.status_code == 201, up.text
    doc_id = up.json()["id"]

    ext = client.post(f"/api/v1/projects/{proj_id}/documents/{doc_id}/extract?mode=heuristic")
    assert ext.status_code == 200, ext.text
    for crit in ext.json():
        u = client.put(
            f"/api/v1/projects/{proj_id}/criteria/{crit['id']}",
            json={"status": "approved", "ambiguity": "clear"},
        )
        assert u.status_code == 200, u.text

    app_res = client.post(f"/api/v1/projects/{proj_id}/documents/{doc_id}/approve")
    assert app_res.status_code == 200, app_res.text

    rel_res = client.post(
        f"/api/v1/projects/{proj_id}/releases/register",
        json={"build_id": "v2.0.0-qa", "environment": "staging"},
    )
    assert rel_res.status_code == 201, rel_res.text
    release_id = rel_res.json()["id"]

    return {
        "org_id": org_id,
        "project_id": proj_id,
        "release_id": release_id,
        "pm_email": pm_email,
        "ba_email": ba_email,
    }


def test_assurance_permissions_and_policy_enforcement(client, identities):
    """Unauthorized roles rejected (403); mandatory cannot use L1; org policy minimums & owner approval enforced."""
    ctx = _setup_project_and_draft_release(client, identities)
    rel_id = ctx["release_id"]
    org_id = ctx["org_id"]
    base = f"/api/v1/releases/{rel_id}/checklist"

    items = client.get(base).json()["items"]
    br01 = next(it for it in items if it["criterion_key"] == "BR-01")
    assert br01["min_assurance_level"] == "L4"
    assert br01["proposed_assurance_level"] == "L4"
    assert br01["policy_min_assurance_level"] == "L2"

    # 1. Tester, Observer, and PM-only cannot change assurance levels
    for role_key in ("tester", "observer"):
        sign_in(client, identities, role_key)
        r1 = client.put(
            f"{base}/items/{br01['id']}/assurance",
            json={"expected_digest": br01["review_digest"], "min_assurance_level": "L3", "justification": "Unauthorized trying downgrade"},
        )
        assert r1.status_code == 403

    _login_user(client, ctx["pm_email"], "Password123!")
    r_pm = client.put(
        f"{base}/items/{br01['id']}/assurance",
        json={"expected_digest": br01["review_digest"], "min_assurance_level": "L3", "justification": "PM unauthorized downgrade attempt"},
    )
    assert r_pm.status_code == 403

    # 2. BA cannot set L1 on mandatory item (default floor L2)
    _login_user(client, ctx["ba_email"], "Password123!")
    r_l1 = client.put(
        f"{base}/items/{br01['id']}/assurance",
        json={"expected_digest": br01["review_digest"], "min_assurance_level": "L1", "justification": "Trying L1 on mandatory criterion"},
    )
    assert r_l1.status_code == 422
    assert "L2 assurance" in r_l1.text

    # 3. Reducing L4 -> L3 without justification or short justification is rejected (422)
    r_no_just = client.put(
        f"{base}/items/{br01['id']}/assurance",
        json={"expected_digest": br01["review_digest"], "min_assurance_level": "L3", "justification": "short"},
    )
    assert r_no_just.status_code == 422
    assert "explicit justification" in r_no_just.text

    # 4. Org Admin raises org policy minimum to L3; mandatory floor enforced; non-admin cannot change org policy
    _login_user(client, ctx["ba_email"], "Password123!")
    r_org_denied = client.put(
        f"/api/v1/organizations/{org_id}/policies",
        json={"mandatory_min_assurance_level": "L3", "optional_min_assurance_level": "L2", "reduction_requires_owner_approval": True},
    )
    assert r_org_denied.status_code == 403

    sign_in(client, identities, "admin")
    r_org_ok = client.put(
        f"/api/v1/organizations/{org_id}/policies",
        json={"mandatory_min_assurance_level": "L3", "optional_min_assurance_level": "L2", "reduction_requires_owner_approval": True},
    )
    assert r_org_ok.status_code == 200
    assert r_org_ok.json()["mandatory_min_assurance_level"] == "L3"

    # Now L2 is also blocked for BR-01 by org policy minimum
    _login_user(client, ctx["ba_email"], "Password123!")
    r_below_org = client.put(
        f"{base}/items/{br01['id']}/assurance",
        json={"expected_digest": br01["review_digest"], "min_assurance_level": "L2", "justification": "Trying L2 despite L3 org minimum"},
    )
    assert r_below_org.status_code == 422
    assert "at least L3" in r_below_org.text

    # Optional item BR-03 is enforced against optional_min_assurance_level (L2 -> L1 rejected)
    br03 = next(it for it in items if it["criterion_key"] == "BR-03")
    r_opt_below = client.put(
        f"{base}/items/{br03['id']}/assurance",
        json={"expected_digest": br03["review_digest"], "min_assurance_level": "L1", "justification": "Trying L1 despite L2 optional org minimum"},
    )
    assert r_opt_below.status_code == 422
    assert "at least L2" in r_opt_below.text

    # When reduction_requires_owner_approval=True, BA can draft L3 but cannot approve reduction (403); Owner can!
    assert client.put(
        f"{base}/items/{br01['id']}/rule",
        json={
            "expected_digest": br01["review_digest"],
            "rule": {"event": "cart.item_added", "provenance": {"kind": "ba_l3"}},
            "min_assurance_level": "L3",
            "assurance_justification": "Lowering BR-01 to L3 with justification pending owner approval.",
        },
    ).status_code == 200
    br01_draft = next(it for it in client.get(base).json()["items"] if it["id"] == br01["id"])
    r_ba_act = client.post(
        f"{base}/items/{br01['id']}/activate-rule",
        json={"decision": "approved", "expected_digest": br01_draft["review_digest"], "confirm_assurance_reduction": True},
    )
    assert r_ba_act.status_code == 403
    assert "Business Owner or Organization Admin" in r_ba_act.text

    sign_in(client, identities, "owner")
    r_owner_act = client.post(
        f"{base}/items/{br01['id']}/activate-rule",
        json={"decision": "approved", "expected_digest": br01_draft["review_digest"], "confirm_assurance_reduction": True},
    )
    assert r_owner_act.status_code == 200


def test_assurance_change_resets_approval_preserves_provenance_and_activates_l3(client, identities):
    """Changing L4 -> L3 persists DB column, preserves BRD provenance & mandatory, resets prior approval, enforces reduction confirmation."""
    ctx = _setup_project_and_draft_release(client, identities)
    rel_id = ctx["release_id"]
    base = f"/api/v1/releases/{rel_id}/checklist"

    _login_user(client, ctx["ba_email"], "Password123!")
    items = client.get(base).json()["items"]
    br01 = next(it for it in items if it["criterion_key"] == "BR-01")
    br02 = next(it for it in items if it["criterion_key"] == "BR-02")
    orig_excerpt = br01["verification_rule"]["provenance"]["source_excerpt"]
    orig_loc = br01["verification_rule"]["provenance"]["source_location"]

    # First approve BR-01 at L4 so we can verify changing L4 -> L3 resets previous approval
    l4_rule = {
        "provenance": {"kind": "code_verified"},
        "trusted_event": "order.checkout_calculated",
        "required_attributes": ["subtotal_minor", "delivery_fee_minor", "total_minor"],
        "predicate": "subtotal_minor >= 0 AND total_minor == subtotal_minor + delivery_fee_minor",
        "boundary_cases": [
            {"payload": {"subtotal_minor": 120000, "delivery_fee_minor": 0, "total_minor": 120000}, "expected": True},
            {"payload": {"subtotal_minor": 120000, "delivery_fee_minor": 0, "total_minor": 128000}, "expected": False},
        ],
    }
    assert client.put(f"{base}/items/{br01['id']}/rule", json={"expected_digest": br01["review_digest"], "rule": l4_rule}).status_code == 200
    br01 = next(it for it in client.get(base).json()["items"] if it["id"] == br01["id"])
    assert client.post(
        f"{base}/items/{br01['id']}/activate-rule",
        json={"decision": "approved", "expected_digest": br01["review_digest"], "note": "Initial L4", "confirm_instrumentation": True},
    ).status_code == 200
    br01_approved = next(it for it in client.get(base).json()["items"] if it["id"] == br01["id"])
    assert br01_approved["verification_rule"]["activated"] is True

    # Reduce BR-01 from L4 -> L3 with an L3 rule matching actual browser telemetry + justification
    l3_rule = {
        "rule_id": "rule-br-01-l3-cart",
        "event": "cart.item_added",
        "human_verification_required": True,
        "provenance": {"kind": "ba_verified_l3", "criterion_key": "BR-01"},
    }
    upd = client.put(
        f"{base}/items/{br01['id']}/rule",
        json={
            "expected_digest": br01_approved["review_digest"],
            "rule": l3_rule,
            "min_assurance_level": "L3",
            "assurance_justification": "Backend checkout telemetry omits line-item prices; verify cart math via L3 rrweb replay and tester check.",
        },
    )
    assert upd.status_code == 200, upd.text
    br01_after = next(it for it in client.get(base).json()["items"] if it["id"] == br01["id"])

    # Verify DB column persisted, previous approval reset, mandatory preserved, original BRD provenance preserved
    assert br01_after["min_assurance_level"] == "L3"
    assert br01_after["proposed_assurance_level"] == "L4"
    assert br01_after["is_assurance_reduced"] is True
    assert br01_after["is_mandatory"] is True
    assert br01_after["verification_rule"]["activated"] is False
    assert br01_after["verification_rule"]["review_status"] == "pending"
    assert br01_after["verification_rule"]["provenance"]["source_excerpt"] == orig_excerpt
    assert br01_after["verification_rule"]["provenance"]["source_location"] == orig_loc

    # Attempting to approve reduced rule WITHOUT confirm_assurance_reduction -> 422
    no_conf = client.post(
        f"{base}/items/{br01['id']}/activate-rule",
        json={"decision": "approved", "expected_digest": br01_after["review_digest"], "note": "Forgot confirmation"},
    )
    assert no_conf.status_code == 422
    assert "explicit approval confirmation" in no_conf.text

    # Approving WITH confirm_assurance_reduction succeeds
    ok_act = client.post(
        f"{base}/items/{br01['id']}/activate-rule",
        json={
            "decision": "approved",
            "expected_digest": br01_after["review_digest"],
            "note": "Approved L3 downgrade",
            "confirm_assurance_reduction": True,
        },
    )
    assert ok_act.status_code == 200, ok_act.text

    # Verify generic DOM ping rule (e.g. "click") fails L3 activation validation
    br02_bad = client.put(
        f"{base}/items/{br02['id']}/rule",
        json={
            "expected_digest": br02["review_digest"],
            "rule": {"event": "click", "provenance": {"kind": "manual"}},
            "min_assurance_level": "L3",
            "assurance_justification": "Attempt generic click rule at L3.",
        },
    )
    assert br02_bad.status_code == 200
    br02_refreshed = next(it for it in client.get(base).json()["items"] if it["id"] == br02["id"])
    assert client.post(
        f"{base}/items/{br02['id']}/activate-rule",
        json={"decision": "approved", "expected_digest": br02_refreshed["review_digest"], "confirm_assurance_reduction": True},
    ).status_code == 422

    # Approve BR-02 properly at L4 so all items can publish
    l4_br02 = {
        "provenance": {"kind": "code_verified"},
        "trusted_event": "order.checkout_calculated, order.placed",
        "required_attributes": ["subtotal_minor", "delivery_fee_minor"],
        "predicate": "(subtotal_minor > 100000 AND delivery_fee_minor == 0) OR (subtotal_minor <= 100000 AND delivery_fee_minor == 8000)",
        "boundary_cases": [
            {"payload": {"subtotal_minor": 100100, "delivery_fee_minor": 0}, "expected": True},
            {"payload": {"subtotal_minor": 100000, "delivery_fee_minor": 0}, "expected": False},
        ],
    }
    assert client.put(
        f"{base}/items/{br02['id']}/rule",
        json={"expected_digest": br02_refreshed["review_digest"], "rule": l4_br02, "min_assurance_level": "L4"},
    ).status_code == 200
    br02_l4 = next(it for it in client.get(base).json()["items"] if it["id"] == br02["id"])
    assert client.post(
        f"{base}/items/{br02['id']}/activate-rule",
        json={"decision": "approved", "expected_digest": br02_l4["review_digest"], "confirm_instrumentation": True},
    ).status_code == 200

    for rem in client.get(base).json()["items"]:
        if not rem["verification_rule"].get("activated"):
            assert client.post(
                f"{base}/items/{rem['id']}/activate-rule",
                json={"decision": "approved", "expected_digest": rem["review_digest"]},
            ).status_code == 200

    pub = client.post(f"{base}/publish")
    assert pub.status_code == 200, pub.text
    assert pub.json()["is_published"] is True

    # Published checklist is immutable (409 on both /assurance and /rule)
    br01_pub = next(it for it in client.get(base).json()["items"] if it["id"] == br01["id"])
    assert client.put(
        f"{base}/items/{br01['id']}/assurance",
        json={"expected_digest": br01_pub["review_digest"], "min_assurance_level": "L2", "justification": "Post-publish mutation attempt"},
    ).status_code == 409

    # Audit history retains assurance_level_changed entry
    with Session(engine) as db:
        evts = db.exec(select(AuditEvent).where(AuditEvent.object_id == str(br01["id"]))).all()
        actions = [e.action for e in evts]
        assert "assurance_level_changed" in actions


def test_downgrade_never_bypasses_failures_defects_or_l3_human_verification(client, identities):
    """Revising & reducing L4 -> L3 must never bypass prior failures/defects; L3 enforces rrweb + relevant interactions + explicit human pass."""
    ctx = _setup_project_and_draft_release(client, identities)
    rel_id = ctx["release_id"]
    base = f"/api/v1/releases/{rel_id}/checklist"

    _login_user(client, ctx["ba_email"], "Password123!")
    items = client.get(base).json()["items"]
    br01 = next(it for it in items if it["criterion_key"] == "BR-01")
    br02 = next(it for it in items if it["criterion_key"] == "BR-02")

    l4_br01 = {
        "provenance": {"kind": "code_verified"},
        "trusted_event": "order.checkout_calculated",
        "required_attributes": ["subtotal_minor", "delivery_fee_minor", "total_minor"],
        "predicate": "subtotal_minor >= 0 AND total_minor == subtotal_minor + delivery_fee_minor",
        "boundary_cases": [
            {"payload": {"subtotal_minor": 120000, "delivery_fee_minor": 0, "total_minor": 120000}, "expected": True},
            {"payload": {"subtotal_minor": 120000, "delivery_fee_minor": 0, "total_minor": 128000}, "expected": False},
        ],
    }
    l4_br02 = {
        "provenance": {"kind": "code_verified"},
        "trusted_event": "order.checkout_calculated",
        "required_attributes": ["subtotal_minor", "delivery_fee_minor"],
        "predicate": "(subtotal_minor > 100000 AND delivery_fee_minor == 0) OR (subtotal_minor <= 100000 AND delivery_fee_minor == 8000)",
        "boundary_cases": [
            {"payload": {"subtotal_minor": 100100, "delivery_fee_minor": 0}, "expected": True},
            {"payload": {"subtotal_minor": 100000, "delivery_fee_minor": 0}, "expected": False},
        ],
    }
    assert client.put(f"{base}/items/{br01['id']}/rule", json={"expected_digest": br01["review_digest"], "rule": l4_br01}).status_code == 200
    assert client.put(f"{base}/items/{br02['id']}/rule", json={"expected_digest": br02["review_digest"], "rule": l4_br02}).status_code == 200
    for it in client.get(base).json()["items"]:
        assert client.post(
            f"{base}/items/{it['id']}/activate-rule",
            json={"decision": "approved", "expected_digest": it["review_digest"], "confirm_instrumentation": True},
        ).status_code == 200
    assert client.post(f"{base}/publish").status_code == 200

    sign_in(client, identities, "admin")
    a1 = client.post(f"/api/v1/releases/{rel_id}/assignments", json={"item_id": br01["id"], "tester_id": identities["tester"]["id"], "is_required": True}).json()
    client.post(f"/api/v1/releases/{rel_id}/assignments", json={"item_id": br02["id"], "tester_id": identities["tester"]["id"], "is_required": True})

    sign_in(client, identities, "tester")
    s1 = client.post(f"/api/v1/assignments/{a1['id']}/sessions/start").json()["session"]
    fail_resp = client.post(
        f"/api/v1/assignments/{a1['id']}/report-failure",
        json={"title": "Subtotal wrong", "description": "Line math off by 10", "severity": "major", "session_id": s1["id"]},
    )
    assert fail_resp.status_code in (200, 201), fail_resp.text

    # BA creates draft checklist revision v2, downgrades BR-01 from L4 -> L3, and republishes
    _login_user(client, ctx["ba_email"], "Password123!")
    assert client.post(f"{base}/revisions").status_code == 201
    v2_items = client.get(base).json()["items"]
    v2_br01 = next(it for it in v2_items if it["criterion_key"] == "BR-01")
    assert client.put(
        f"{base}/items/{v2_br01['id']}/rule",
        json={
            "expected_digest": v2_br01["review_digest"],
            "rule": {"rule_id": "rule-br01-l3", "event": "cart.item_added", "provenance": {"kind": "ba_l3"}},
            "min_assurance_level": "L3",
            "assurance_justification": "Lowering BR-01 to L3 to use consented browser recording and human check.",
        },
    ).status_code == 200
    for it in client.get(base).json()["items"]:
        is_red = it["is_assurance_reduced"]
        assert client.post(
            f"{base}/items/{it['id']}/activate-rule",
            json={
                "decision": "approved",
                "expected_digest": it["review_digest"],
                "confirm_instrumentation": it["min_assurance_level"] == "L4",
                "confirm_assurance_reduction": is_red,
            },
        ).status_code == 200
    assert client.post(f"{base}/publish").status_code == 200

    # Even after revision + downgrade to L3, readiness is STILL blocked by prior failure & open defect!
    readiness = client.get(f"/api/v1/releases/{rel_id}/readiness").json()
    assert readiness["is_ready"] is False
    assert any("Prior failed" in b or "defect" in b.lower() for b in readiness["blockers"])


def test_l3_requires_rrweb_relevant_interaction_and_explicit_human_pass():
    """Unit check: generic interaction matching and rrweb-less browser events fail L3."""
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
        verification_status="no_evidence",
    )
    rrweb_evt = EvidenceEvent(
        session_id=session.id, source="browser_rrweb", event_type="rrweb.batch_recorded",
        trust_tier="browser_untrusted", occurred_at=utc_now(), payload={"events": VALID_RRWEB_EVENTS}, hash="h0",
    )
    promo_evt = EvidenceEvent(
        session_id=session.id, source="browser_sdk", event_type="promotion.field_edited",
        trust_tier="browser_untrusted", occurred_at=utc_now(), payload={"action": "change", "target": "promotion-field"}, hash="h1",
    )
    cart_evt = EvidenceEvent(
        session_id=session.id, source="browser_sdk", event_type="cart.item_added",
        trust_tier="browser_untrusted", occurred_at=utc_now(), payload={"action": "click", "target": "add-to-cart"}, hash="h2",
    )

    # 1. Generic event name "click" rejected even with rrweb + click events
    _, status, _ = evaluate_session_evidence(session, "L3", {"event": "click", "activated": True}, [rrweb_evt, cart_evt], [])
    assert status == "insufficient"

    # 2. Coupon rule "promotion.field_edited" NOT satisfied by unrelated cart.item_added alone!
    _, status, _ = evaluate_session_evidence(session, "L3", {"event": "promotion.field_edited", "activated": True}, [rrweb_evt, cart_evt], [])
    assert status == "insufficient"

    # 3. Genuine rrweb + relevant promotion interaction rejects failed human attestation, accepts passed
    _, status, _ = evaluate_session_evidence(session, "L3", {"event": "promotion.field_edited", "activated": True}, [rrweb_evt, promo_evt], [], tester_attestation="failed")
    assert status == "insufficient"

    lvl, status, reason = evaluate_session_evidence(session, "L3", {"event": "promotion.field_edited", "activated": True}, [rrweb_evt, promo_evt], [], tester_attestation="passed")
    assert (lvl, status) == ("L3", "verified")
    assert "explicit human verification" in reason.lower()
