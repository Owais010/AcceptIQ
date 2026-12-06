import re
import hmac
import hashlib
import uuid
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional
from fastapi import HTTPException
from sqlmodel import Session, select
from app.modules.releases.models import ReleaseCycle, ChecklistVersion, ChecklistItem, Assignment, utc_now
from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion
from app.modules.organizations.models import Project, ProjectRole
from app.core.config import settings

import os
import json
import httpx
from app.core.config import settings

def clean_sentence_truncate(text: str, max_chars: int = 140) -> str:
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    # Cut at last space before max_chars without cutting mid-word
    cut = text[:max_chars].rsplit(" ", 1)[0]
    return f"{cut}..."


SHOPFLOW_REVIEWED_STEPS: Dict[str, Dict[str, Any]] = {
    "AC-01": {
        "purpose": "Verify synthetic customer sign-in authentication, valid credential acceptance, and invalid password boundary rejection.",
        "preconditions": "ShopFlow staging application active at http://127.0.0.1:4173 with seeded synthetic customer accounts.",
        "steps": [
            "1. Navigate to the ShopFlow sign-in view at /login on the staging environment.",
            "2. Enter valid synthetic customer credentials (customer@shopflow.internal) and confirm successful session initiation.",
            "3. Sign out of the session and attempt authentication using an incorrect password.",
            "4. Verify that an explicit 401 Unauthorized status and clear error message are displayed without stack trace leakage.",
            "5. Verify that sensitive customer credentials and plaintext passwords are never exposed in browser storage or client payloads."
        ],
        "expected_outcome": "Valid customer credentials authenticate successfully; invalid credentials fail cleanly with an informative error message.",
        "boundary_case": "Invalid password, non-existent customer username, and empty password fields must be rejected safely.",
        "min_assurance_level": "L3",
    },
    "AC-02": {
        "purpose": "Verify product catalog listings, accurate INR currency pricing, SKU references, and inventory availability indicators.",
        "preconditions": "ShopFlow staging catalog seeded with products in various inventory states.",
        "steps": [
            "1. Navigate to the ShopFlow catalog view at / on the staging environment.",
            "2. Inspect listed products and confirm each item displays authoritative SKU, item title, and unit price in INR.",
            "3. Confirm that in-stock merchandise presents an enabled 'Add to Cart' action.",
            "4. Locate out-of-stock items and confirm they are visibly designated as out of stock.",
            "5. Attempt to add an out-of-stock item and ensure the application blocks addition without throwing an error."
        ],
        "expected_outcome": "Product listings accurately show item name, SKU, price in INR, and inventory availability status.",
        "boundary_case": "Zero inventory products must disable purchase actions and display out-of-stock status clearly.",
        "min_assurance_level": "L3",
    },
    "AC-03": {
        "purpose": "Verify shopping cart quantity increment/decrement operations and instantaneous line total recalculations.",
        "preconditions": "ShopFlow staging active with at least one in-stock item added to active cart.",
        "steps": [
            "1. Add an available product (e.g. Wireless Mouse, INR 500) to the shopping cart.",
            "2. Open the cart view and inspect initial unit price, quantity (1), and line total (INR 500).",
            "3. Increase item quantity to 3 and verify line total recalculates to exactly INR 1,500 without rounding lag.",
            "4. Decrease quantity back to 1 and verify line total recalculates to INR 500.",
            "5. Attempt to decrement quantity below 1 and confirm the minimum boundary limit is enforced."
        ],
        "expected_outcome": "Line total updates deterministically according to unit price multiplied by quantity with boundary limits enforced.",
        "boundary_case": "Quantity boundary limits (minimum 1, maximum available inventory) are strictly enforced.",
        "min_assurance_level": "L3",
    },
    "AC-04": {
        "purpose": "Verify item removal from cart, subtotal recalculation, and empty state transition.",
        "preconditions": "Cart loaded with multiple distinct items on ShopFlow staging.",
        "steps": [
            "1. Add two distinct items to the shopping cart (e.g. Mouse INR 500 and Keyboard INR 1,200).",
            "2. Confirm cart displays subtotal of INR 1,700 and item count of 2.",
            "3. Click the 'Remove' action on the first item and verify instantaneous line removal.",
            "4. Verify updated cart subtotal reflects remaining item (INR 1,200) and item count decreases to 1.",
            "5. Remove the final item and confirm cart transitions cleanly to an empty state with zero subtotal."
        ],
        "expected_outcome": "Subtotal reflects only active remaining items; removing all items transitions cart to empty state with zero subtotal.",
        "boundary_case": "Removing all items resets subtotal to zero and disables checkout progression.",
        "min_assurance_level": "L3",
    },
    "AC-05": {
        "purpose": "Verify strict inequality free delivery threshold rule (subtotal strictly greater than INR 1,000 for free delivery).",
        "preconditions": "ShopFlow staging checkout workflow accessible with items available across price thresholds.",
        "steps": [
            "1. Open ShopFlow staging and ensure an active customer session.",
            "2. Add merchandise with cart subtotal equal to or less than INR 1,000 (e.g. Mousepad at INR 400 or Mouse at INR 999).",
            "3. Proceed to checkout and confirm that standard delivery fee of INR 80.00 is charged (delivery_fee_minor = 8000).",
            "4. Increase cart merchandise so eligible subtotal exceeds INR 1,000 (e.g. Keychron Keyboard at INR 1,200).",
            "5. Confirm checkout recalculates delivery fee to exactly FREE (INR 0.00) and signed backend order event matches the rule."
        ],
        "expected_outcome": "Free delivery applies strictly when subtotal > INR 1,000. Carts with subtotal <= INR 1,000 incur standard INR 80 delivery fee.",
        "boundary_case": "INR 999.00 -> INR 80 fee; INR 1,000.00 -> INR 80 fee (NOT free); INR 1,001.00+ -> INR 0.00 fee.",
        "min_assurance_level": "L4",
    },
    "AC-06": {
        "purpose": "Verify SAVE10 promotional coupon code application, 10% discount deduction, and round-half-up minor unit calculation.",
        "preconditions": "ShopFlow staging active with eligible items in shopping cart.",
        "steps": [
            "1. Add items to shopping cart to achieve an eligible subtotal (e.g. Subtotal INR 1,000).",
            "2. Enter promotional coupon code 'SAVE10' into the discount input field and click Apply.",
            "3. Confirm successful coupon application banner and verify 10% discount (INR 100) is deducted from subtotal.",
            "4. Confirm total payable recalculates correctly (post-discount subtotal plus applicable delivery fee).",
            "5. Verify round-half-up minor unit calculation holds for fractional amounts."
        ],
        "expected_outcome": "Subtotal is discounted by 10%; total payable reflects discounted subtotal plus applicable delivery fee.",
        "boundary_case": "Verify coupon application on odd-numbered subtotal amounts with round-half-up penny precision.",
        "min_assurance_level": "L4",
    },
    "AC-07": {
        "purpose": "Verify invalid, expired, or malformed coupon code rejection and preservation of existing cart totals.",
        "preconditions": "ShopFlow staging active with items in shopping cart.",
        "steps": [
            "1. Add merchandise to the cart and locate the coupon code input field.",
            "2. Enter an invalid or unrecognized coupon code (e.g. 'EXPIRED99') and submit.",
            "3. Confirm that an informative error message is displayed indicating the code is invalid.",
            "4. Verify that zero discount is applied and cart subtotal and delivery fee calculations remain unaffected.",
            "5. Submit special characters or whitespace-only strings and confirm graceful input validation."
        ],
        "expected_outcome": "Invalid coupon codes are rejected with an informative error message without altering cart calculations.",
        "boundary_case": "Whitespace strings, unknown coupon keys, and expired codes must be safely rejected.",
        "min_assurance_level": "L3",
    },
    "AC-08": {
        "purpose": "Verify unique order reference generation, itemized total integer arithmetic match, and server persistence.",
        "preconditions": "Cart assembled with items, applicable delivery fee, and customer shipping address in staging.",
        "steps": [
            "1. Complete item selection and enter valid customer delivery destination.",
            "2. Review order summary confirming subtotal, discount, and delivery fee match the total payable.",
            "3. Click 'Place Order' using synthetic authorization and record the generated unique order reference.",
            "4. Verify server-persisted order record status transitions to 'placed'.",
            "5. Verify authenticated signed backend event matches confirmed itemized calculation exactly."
        ],
        "expected_outcome": "Unique order record persisted with status 'placed'; integer sum constraint (subtotal - discount + delivery_fee) satisfied.",
        "boundary_case": "Network disconnect during submission or duplicate submission must not create duplicate order records.",
        "min_assurance_level": "L4",
    },
    "AC-09": {
        "purpose": "Verify order confirmation view presentation, unique reference display, and complete persisted item details.",
        "preconditions": "Order successfully submitted on ShopFlow staging.",
        "steps": [
            "1. Complete checkout placement for an order in ShopFlow staging.",
            "2. Verify immediate redirection to the order confirmation presentation.",
            "3. Confirm screen clearly displays unique order reference, placed timestamp, delivery destination, and item breakdown.",
            "4. Refresh the confirmation page or navigate away and back to confirm data persistence.",
            "5. Verify link to view the order in Order History functions correctly."
        ],
        "expected_outcome": "Order confirmation screen presents complete persisted order details and unique reference number.",
        "boundary_case": "Reloading the confirmation screen must render persisted details without re-submitting order.",
        "min_assurance_level": "L3",
    },
    "AC-10": {
        "purpose": "Verify customer order history multi-tenant scoping and strict isolation against unauthorized cross-account access.",
        "preconditions": "Two distinct synthetic customer accounts seeded in staging with orders placed.",
        "steps": [
            "1. Sign in as synthetic customer Alpha and navigate to /account/orders.",
            "2. Confirm listed orders belong exclusively to customer Alpha and record an order reference.",
            "3. Sign out and sign in as synthetic customer Beta.",
            "4. Navigate to /account/orders and verify customer Alpha orders are completely absent.",
            "5. Attempt direct API request or URL access to customer Alpha order reference as customer Beta and verify 403 or 404 rejection."
        ],
        "expected_outcome": "Multi-tenant order query filtered by customer ID; cross-customer ID requests return 404 or 403.",
        "boundary_case": "Direct ID manipulation in URL or API parameters must be strictly blocked.",
        "min_assurance_level": "L3",
    },
    "AC-11": {
        "purpose": "Verify customer cancellation of unshipped orders and orderly transition to cancelled state.",
        "preconditions": "Authenticated customer account with at least one order in 'placed' status.",
        "steps": [
            "1. Navigate to customer Order History and locate an unshipped order in 'placed' status.",
            "2. Click the 'Cancel Order' action and confirm the cancellation prompt.",
            "3. Verify order status immediately transitions to 'cancelled' in the UI and backend database.",
            "4. Confirm cancellation timestamp is recorded accurately on the order record.",
            "5. Attempt to cancel an already cancelled or shipped order and verify action is disallowed."
        ],
        "expected_outcome": "Order status updated to 'cancelled'; subsequent fulfillment workflows halted.",
        "boundary_case": "Orders already shipped or previously cancelled cannot be cancelled again.",
        "min_assurance_level": "L3",
    },
    "AC-12": {
        "purpose": "Verify synthetic refund transaction creation and reconciliation matching cancelled order total.",
        "preconditions": "Customer order with known payment total cancelled in ShopFlow staging.",
        "steps": [
            "1. Initiate cancellation on an unshipped order with known payment total (e.g. INR 1,200).",
            "2. Inspect order detail and backend records for synthetic refund generation.",
            "3. Confirm refund record references the original order ID and refund amount matches total paid.",
            "4. Verify refund transaction status is recorded as 'completed' with accurate timestamp.",
            "5. Verify no external payment gateway communication occurred during synthetic refund creation."
        ],
        "expected_outcome": "Refund record created linking order_id, amount_minor, and timestamp with status completed.",
        "boundary_case": "Refund amount must exactly match order total without currency minor unit discrepancies.",
        "min_assurance_level": "L4",
    },
    "AC-13": {
        "purpose": "Perform business tester qualitative usability assessment of checkout fee transparency and return policy clarity.",
        "preconditions": "ShopFlow staging checkout workflow operational across mobile and desktop viewport sizes.",
        "steps": [
            "1. Walk through the complete ShopFlow checkout progression as an end customer.",
            "2. Review presentation of itemized line charges, delivery fee indicators, and promotional discounts.",
            "3. Confirm terms of service, return policy references, and customer contact information are clear.",
            "4. Record qualitative observations, usability notes, and UX satisfaction rating in tester notes.",
            "5. Submit qualitative assessment attestation for business sign-off review."
        ],
        "expected_outcome": "Subjective assessment recorded with tester notes and qualitative satisfaction rating (L1/L2 attestation).",
        "boundary_case": "Subjective feedback captured with detailed tester rationale.",
        "min_assurance_level": "L1",
    }
}


def derive_checklist_item_details(
    crit: AcceptanceCriterion,
    cycle: ReleaseCycle
) -> Dict[str, Any]:
    """
    Deterministically derives structured preconditions, numbered actions, expected outcome,
    boundary cases, and verification rules from the actual acceptance criterion.
    Clearly labeled as automated heuristic generation requiring Business Analyst review
    unless matching curated reviewed criteria.
    Does not invent unverified business prerequisites (e.g. fake KYC or carrier accounts).
    """
    text = (crit.criterion_text or "").strip()
    title = (crit.title or "Requirement Verification").strip()
    key = crit.key or "AC"
    loc = crit.source_location or "BRD Specification"

    lower = f"{title} {text}".lower()

    # Determine domain categorization
    if any(k in lower for k in ["payment", "transfer", "balance", "ledger", "deposit", "withdrawal", "fee", "financial", "transaction", "subtotal", "total", "discount", "refund", "interest"]):
        domain = "financial"
    elif any(k in lower for k in ["shipment", "warehouse", "tracking", "carrier", "delivery", "dispatch", "inventory", "package", "logistics", "freight", "consignment"]):
        domain = "logistics"
    elif any(k in lower for k in ["sign-in", "login", "password", "auth", "token", "permission", "role", "credential", "session", "mfa"]):
        domain = "auth"
    elif any(k in lower for k in ["catalog", "cart", "product", "checkout", "store", "price", "order", "coupon"]):
        domain = "commerce"
    elif any(k in lower for k in ["document", "pdf", "report", "certificate", "export", "file", "download", "invoice"]):
        domain = "reporting"
    else:
        domain = "general"

    # Derive Assurance Level and Verification Rule
    has_math = bool(re.search(r"(\d+(\.\d+)?|\bfee\b|\brate\b|\btotal\b|\bzero\b|\bbalance\b)", lower))
    is_trusted_tier = crit.is_mandatory and (has_math or domain in ("financial", "commerce"))

    if is_trusted_tier:
        min_level = "L4"
        if "delivery_fee" in lower or ("fee" in lower and any(k in lower for k in ["delivery", "cart", "order", "checkout", "shipping"])):
            event_name = "order.placed, order.checkout_calculated"
            pred = "(subtotal_minor > 100000 AND delivery_fee_minor == 0) OR (subtotal_minor <= 100000 AND delivery_fee_minor == 8000)"
            attrs = ["subtotal_minor", "delivery_fee_minor"]
            cases = [
                {"payload": {"subtotal_minor": 120000, "delivery_fee_minor": 0}, "expected": True},
                {"payload": {"subtotal_minor": 80000, "delivery_fee_minor": 8000}, "expected": True},
                {"payload": {"subtotal_minor": 120000, "delivery_fee_minor": 8000}, "expected": False},
            ]
        elif "balance" in lower or "transfer" in lower:
            event_name = f"{domain}.{key.lower().replace('-', '_')}_completed"
            pred = "transfer_status == 'settled' AND balance_reconciled == true"
            attrs = ["transfer_status", "balance_reconciled"]
            cases = [
                {"payload": {"transfer_status": "settled", "balance_reconciled": True}, "expected": True},
                {"payload": {"transfer_status": "pending", "balance_reconciled": False}, "expected": False},
            ]
        elif "discount" in lower or "rate" in lower or "coupon" in lower:
            event_name = f"{domain}.{key.lower().replace('-', '_')}_completed"
            pred = "discount_applied == true AND error_count == 0"
            attrs = ["discount_applied", "error_count"]
            cases = [
                {"payload": {"discount_applied": True, "error_count": 0}, "expected": True},
                {"payload": {"discount_applied": False, "error_count": 1}, "expected": False},
            ]
        else:
            event_name = f"{domain}.{key.lower().replace('-', '_')}_completed"
            pred = "status == 'completed' AND error_count == 0"
            attrs = ["status", "error_count"]
            cases = [
                {"payload": {"status": "completed", "error_count": 0}, "expected": True},
                {"payload": {"status": "failed", "error_count": 1}, "expected": False},
            ]

        rule: Dict[str, Any] = {
            "trusted_event": event_name,
            "predicate": pred,
            "required_attributes": attrs,
            "boundary_cases": cases,
            "is_heuristic_rule": True,
            "requires_ba_review": True,
            "activated": False
        }
    elif domain in ("reporting", "document"):
        min_level = "L2"
        rule = {"artifact": f"{key.lower()}_audit_record", "is_heuristic_rule": True, "requires_ba_review": True, "activated": False}
    elif any(k in lower for k in ["screen", "display", "page", "button", "view", "click", "form"]):
        min_level = "L3"
        rule = {"event": f"{domain}.interaction_completed", "is_heuristic_rule": True, "requires_ba_review": True, "activated": False}
    elif not crit.is_mandatory:
        min_level = "L1"
        rule = {"self_report": True, "is_heuristic_rule": True, "requires_ba_review": True, "activated": True}
    else:
        min_level = "L3"
        rule = {"event": f"{domain}.step_verified", "is_heuristic_rule": True, "requires_ba_review": True, "activated": False}

    # ShopFlow specific reviewed criteria matching
    if cycle.is_demo_fixture and key in SHOPFLOW_REVIEWED_STEPS:
        reviewed = SHOPFLOW_REVIEWED_STEPS[key]
        purpose = reviewed["purpose"]
        preconditions = reviewed["preconditions"]
        steps = reviewed["steps"]
        expected_outcome = reviewed["expected_outcome"]
        boundary_case = reviewed["boundary_case"]
        min_level = reviewed.get("min_assurance_level", min_level)
        is_heuristic = False
        notice = "Reviewed business test specification for ShopFlow demonstration."
    else:
        # Clean derivation without mid-word truncation
        preconditions = f"Target environment '{cycle.environment}' provisioned with feature accessible per {loc}."
        snippet = clean_sentence_truncate(text, 140)
        steps = [
            f"1. Navigate to target workflow for '{title}' in {cycle.environment} ({loc}).",
            f"2. Initiate the business transaction or interaction defined in requirement: '{snippet}'.",
            f"3. Submit transaction and monitor response attributes for correct business calculation.",
            f"4. Verify that the observed outcome satisfies the acceptance condition: '{snippet}'.",
            f"5. Test negative boundary and exception paths: {crit.missing_details or 'Submit invalid/edge-case input and ensure system rejects transaction safely without data corruption.'}"
        ]
        purpose = f"Verify compliance with requirement [{key}] '{title}' for release {cycle.build_id} ({cycle.environment})."
        expected_outcome = text
        boundary_case = crit.missing_details or f"Validate boundary limits and error resilience for {key}."
        is_heuristic = True
        notice = "Generated via automated heuristic extraction. Requires Business Analyst review and confirmation of actual supported event mappings before release sign-off."

    rule = {**rule, 'activated': False, 'requires_ba_review': True, 'review_status': 'pending', 'version': 1,
            'provenance': {'kind': 'deterministic_heuristic', 'criterion_key': key, 'source_location': loc,
                           'source_excerpt': crit.source_excerpt, 'requirement_text': text}}
    return {
        "is_heuristic": is_heuristic,
        "requires_ba_review": is_heuristic,
        "heuristic_notice": notice,
        "purpose": purpose,
        "preconditions": preconditions,
        "steps": steps,
        "expected_outcome": expected_outcome,
        "boundary_case": boundary_case,
        "min_assurance_level": min_level,
        "verification_rule": rule
    }

def generate_live_checklist_item_details(
    crit: AcceptanceCriterion,
    cycle: ReleaseCycle
) -> Optional[Dict[str, Any]]:
    """
    Connects to live LLM provider adapters (OpenAI or Gemini) when credentials
    are present in the environment to generate structured checklist criteria.
    """
    openai_key = os.environ.get("OPENAI_API_KEY")
    gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")

    if not openai_key and not gemini_key:
        return None

    prompt = (
        f"Generate structured UAT test checklist item details for requirement [{crit.key}] '{crit.title}':\n"
        f"Description: {crit.criterion_text}\n"
        f"Mandatory: {crit.is_mandatory}\n"
        f"Target Environment: {cycle.environment}\n"
        f"Return JSON with keys: purpose, preconditions, steps (list of 5 strings), expected_outcome, boundary_case, min_assurance_level (L1/L2/L3/L4), verification_rule (dict)."
    )

    try:
        if openai_key:
            url = "https://api.openai.com/v1/chat/completions"
            headers = {"Authorization": f"Bearer {openai_key}", "Content-Type": "application/json"}
            payload = {
                "model": "gpt-4o-mini",
                "messages": [
                    {"role": "system", "content": "You are a senior QA/UAT architect. Return only JSON."},
                    {"role": "user", "content": prompt}
                ],
                "response_format": {"type": "json_object"}
            }
            resp = httpx.post(url, headers=headers, json=payload, timeout=20.0)
            if resp.status_code == 200:
                data = resp.json()
                content = json.loads(data["choices"][0]["message"]["content"])
                content["is_heuristic"] = False
                content["requires_ba_review"] = True
                content["provider"] = "openai"
                return content
        elif gemini_key:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={gemini_key}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"response_mime_type": "application/json"}
            }
            resp = httpx.post(url, json=payload, timeout=20.0)
            if resp.status_code == 200:
                data = resp.json()
                raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
                content = json.loads(raw_text)
                content["is_heuristic"] = False
                content["requires_ba_review"] = True
                content["provider"] = "gemini"
                return content
    except Exception:
        pass

    return None

def generate_checklist_item_details(
    crit: AcceptanceCriterion,
    cycle: ReleaseCycle
) -> Dict[str, Any]:
    """
    Generates checklist details using live AI provider if configured,
    or falls back to deterministic heuristic derivation clearly labeled for BA review.
    """
    live_details = generate_live_checklist_item_details(crit, cycle)
    if live_details:
        return live_details
    return derive_checklist_item_details(crit, cycle)

def verify_webhook_signature(payload_bytes: bytes, signature_header: Optional[str], secret: str) -> bool:
    if not signature_header or not secret:
        return True  # If no secret configured, allow authenticated Bearer/session
    computed = hmac.new(secret.encode(), payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(computed, signature_header)

def ingest_deployment_event(
    db: Session,
    project_id: uuid.UUID,
    event_id: str,
    build_id: str,
    commit_sha: str = "",
    environment: str = "staging",
    source: str = "github-actions",
    deadline_days: int = 5
) -> ReleaseCycle:
    # 1. Check duplicate event_id
    existing_by_event = db.exec(select(ReleaseCycle).where(ReleaseCycle.event_id == event_id)).first()
    if existing_by_event:
        return existing_by_event

    # 2. Check duplicate (project, environment, build_id)
    existing_by_build = db.exec(
        select(ReleaseCycle).where(
            ReleaseCycle.project_id == project_id,
            ReleaseCycle.environment == environment,
            ReleaseCycle.build_id == build_id
        )
    ).first()
    if existing_by_build:
        return existing_by_build

    # 3. Find latest approved document version for project
    doc_version = db.exec(
        select(DocumentVersion)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Document.project_id == project_id, DocumentVersion.is_approved == True)
        .order_by(DocumentVersion.approved_at.desc(), DocumentVersion.version_number.desc(), DocumentVersion.created_at.desc())
    ).first()

    status = "draft_review" if doc_version else "awaiting_requirements"
    deadline = utc_now() + timedelta(days=deadline_days)

    # Supersede any previous active release cycles in the same project and environment under row lock
    previous_active = db.exec(
        select(ReleaseCycle)
        .where(
            ReleaseCycle.project_id == project_id,
            ReleaseCycle.environment == environment,
            ReleaseCycle.status.in_(["active", "draft_review", "in_testing"])
        )
        .with_for_update()
    ).all()
    for prev in previous_active:
        prev.status = "superseded"
        prev.updated_at = utc_now()
        db.add(prev)

    cycle = ReleaseCycle(
        project_id=project_id,
        environment=environment,
        build_id=build_id,
        commit_sha=commit_sha,
        event_id=event_id,
        source=source,
        document_version_id=doc_version.id if doc_version else None,
        status=status,
        deadline=deadline,
    )
    db.add(cycle)
    db.commit()
    db.refresh(cycle)

    # 4. If approved document version exists, generate draft checklist
    if doc_version:
        generate_checklist_from_version(db, cycle, doc_version)

    return cycle

def generate_checklist_from_version(
    db: Session,
    cycle: ReleaseCycle,
    doc_version: DocumentVersion
) -> ChecklistVersion:
    if not doc_version.criteria_snapshot:
        raise HTTPException(409, 'Approved baseline has no content snapshot; a reviewed revision is required.')
    computed_digest = hashlib.sha256(json.dumps(doc_version.criteria_snapshot, sort_keys=True,
        separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    if doc_version.content_digest and doc_version.content_digest != computed_digest:
        raise HTTPException(409, 'Approved baseline integrity check failed.')
    # Check if a checklist version already exists for this cycle
    existing_cl = db.exec(select(ChecklistVersion).where(ChecklistVersion.release_id == cycle.id)).first()
    if existing_cl:
        return existing_cl

    cl_version = ChecklistVersion(
        release_id=cycle.id,
        version_number=1,
        is_published=False
    )
    db.add(cl_version)
    db.commit()
    db.refresh(cl_version)

    # Releases consume approved content, never the mutable current document rows.
    criteria = [AcceptanceCriterion.model_validate(value) for value in doc_version.criteria_snapshot]

    for crit in criteria:
        details = generate_checklist_item_details(crit, cycle)
        rule_payload = dict(details["verification_rule"] or {})
        rule_payload.setdefault("proposed_assurance_level", details["min_assurance_level"])
        item = ChecklistItem(
            checklist_version_id=cl_version.id,
            criterion_key=crit.key,
            criterion_id=crit.id,
            title=crit.title,
            purpose=details["purpose"],
            preconditions=details["preconditions"],
            steps=details["steps"],
            expected_outcome=details["expected_outcome"],
            is_mandatory=crit.is_mandatory,
            min_assurance_level=details["min_assurance_level"],
            verification_rule=rule_payload,
            boundary_case=details["boundary_case"]
        )
        db.add(item)

    db.commit()
    return cl_version


def _bind_cycle_to_doc_version(
    db: Session,
    cycle: ReleaseCycle,
    doc_version: DocumentVersion,
    actor_id: Optional[uuid.UUID] = None,
) -> ChecklistVersion:
    """Bind an awaiting ReleaseCycle to an approved baseline and generate draft checklist items."""
    cl_version = generate_checklist_from_version(db, cycle, doc_version)
    cycle.document_version_id = doc_version.id
    if cycle.status == "awaiting_requirements":
        cycle.status = "draft_review"
    cycle.updated_at = utc_now()
    db.add(cycle)
    if actor_id:
        from app.modules.requirements.service import record_decision
        record_decision(
            db,
            "release_bound_to_approved_baseline",
            actor_id,
            cycle,
            cycle.id,
            result="accepted",
            document_version_id=str(doc_version.id),
            checklist_version_id=str(cl_version.id),
        )
    return cl_version


def bind_approved_document_to_awaiting_releases(
    db: Session,
    project_id: uuid.UUID,
    doc_version: DocumentVersion,
    actor_id: Optional[uuid.UUID] = None,
) -> List[ReleaseCycle]:
    """Bind any releases awaiting requirements for this project to a newly approved baseline."""
    if not doc_version or not doc_version.is_approved:
        return []

    awaiting_cycles = db.exec(
        select(ReleaseCycle)
        .where(
            ReleaseCycle.project_id == project_id,
            ReleaseCycle.status == "awaiting_requirements",
        )
        .order_by(ReleaseCycle.created_at.asc())
        .with_for_update()
    ).all()
    if not awaiting_cycles:
        return []

    bound: List[ReleaseCycle] = []
    for cycle in awaiting_cycles:
        _bind_cycle_to_doc_version(db, cycle, doc_version, actor_id=actor_id)
        bound.append(cycle)

    db.commit()
    for cycle in bound:
        db.refresh(cycle)
    return bound


def generate_checklist_for_awaiting_release(
    db: Session,
    release_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> tuple[ReleaseCycle, ChecklistVersion]:
    """Bind an awaiting_requirements release to the project's approved baseline and generate draft items."""
    cycle = db.exec(
        select(ReleaseCycle)
        .where(ReleaseCycle.id == release_id)
        .with_for_update()
    ).first()
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    if cycle.status in ("approved", "superseded", "rejected", "canceled"):
        raise HTTPException(status_code=409, detail=f"Cannot generate checklist for a {cycle.status} release cycle.")

    existing_cl = db.exec(
        select(ChecklistVersion)
        .where(ChecklistVersion.release_id == cycle.id)
        .order_by(ChecklistVersion.version_number.desc())
    ).first()
    if existing_cl and cycle.document_version_id:
        if cycle.status == "awaiting_requirements":
            cycle.status = "draft_review"
            cycle.updated_at = utc_now()
            db.add(cycle)
            db.commit()
            db.refresh(cycle)
        return cycle, existing_cl

    doc_version = db.exec(
        select(DocumentVersion)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(Document.project_id == cycle.project_id, DocumentVersion.is_approved == True)
        .order_by(DocumentVersion.approved_at.desc(), DocumentVersion.version_number.desc(), DocumentVersion.created_at.desc())
    ).first()
    if not doc_version:
        raise HTTPException(
            status_code=400,
            detail="No approved requirements baseline exists for this project. Approve a BRD in Requirement Studio first.",
        )

    cl_version = _bind_cycle_to_doc_version(db, cycle, doc_version, actor_id=actor_id)
    db.commit()
    db.refresh(cycle)
    db.refresh(cl_version)
    return cycle, cl_version

def publish_checklist_version(db: Session, release_id: uuid.UUID, user_id: uuid.UUID) -> ChecklistVersion:
    from app.modules.releases.governance import publish_reviewed_checklist
    return publish_reviewed_checklist(db, release_id, user_id)


def activate_checklist_item_rule(db: Session, release_id: uuid.UUID, item_id: uuid.UUID,
                                 user_id: uuid.UUID, expected_digest: str = '',
                                 confirm_instrumentation: bool = False) -> ChecklistItem:
    from app.modules.releases.governance import review_rule
    return review_rule(db, release_id, item_id, user_id, 'approved', expected_digest,
                       confirm_instrumentation=confirm_instrumentation)


def create_assignment(
    db: Session,
    release_id: uuid.UUID,
    item_id: uuid.UUID,
    tester_id: uuid.UUID,
    is_required: bool = True,
    actor_id: uuid.UUID | None = None
) -> Assignment:
    from app.modules.organizations.models import ProjectRole

    # Row lock release cycle to prevent creating assignments on approved/superseded cycles
    cycle = db.exec(
        select(ReleaseCycle)
        .where(ReleaseCycle.id == release_id)
        .with_for_update()
    ).first()
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")
    if cycle.status in ("approved", "superseded"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot assign testers on a {cycle.status} release cycle."
        )

    from app.modules.releases.eligibility import eligible_tester
    from app.modules.requirements.service import reject_decision, record_decision
    if not eligible_tester(db, cycle.project_id, tester_id):
        reject_decision(db, 'assignment_rejected', actor_id, cycle, 403,
                        "Assignee must be an active organization member with the 'tester' role on this project.", tester_id)
    item = db.get(ChecklistItem, item_id)
    version = db.get(ChecklistVersion, item.checklist_version_id) if item else None
    if not item or not version or version.release_id != cycle.id:
        reject_decision(db, 'assignment_rejected', actor_id, cycle, 404, 'Checklist item not found in this release.', item_id)

    existing = db.exec(
        select(Assignment).where(
            Assignment.release_id == release_id,
            Assignment.item_id == item_id,
            Assignment.tester_id == tester_id,
            Assignment.status != "removed"
        )
    ).first()
    if existing:
        existing.is_required = is_required
        record_decision(db, 'assignment_updated', actor_id, cycle, existing.id, result='accepted', is_required=is_required)
        db.add(existing)
        db.commit()
        db.refresh(existing)
        return existing

    assignment = Assignment(
        release_id=release_id,
        item_id=item_id,
        tester_id=tester_id,
        is_required=is_required,
        status="not_started"
    )
    db.add(assignment)
    record_decision(db, 'tester_assigned', actor_id, cycle, assignment.id,
                    result='accepted', tester_id=str(tester_id), item_id=str(item_id), release_id=str(cycle.id))
    db.commit()
    db.refresh(assignment)
    return assignment

def update_assignment_status(
    db: Session,
    assignment_id: uuid.UUID,
    user_id: uuid.UUID,
    status: str,
    notes: Optional[str] = None
) -> Assignment:
    assignment = db.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")

    # Row lock release cycle to prevent updating assignments on approved/superseded cycles
    cycle = db.exec(
        select(ReleaseCycle)
        .where(ReleaseCycle.id == assignment.release_id)
        .with_for_update()
    ).first()
    if cycle and cycle.status in ("approved", "superseded"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot update assignment on a {cycle.status} release cycle."
        )

    from app.modules.releases.eligibility import require_execution_eligibility
    require_execution_eligibility(db, assignment, assignment.tester_id, cycle)

    allowed_statuses = {"not_started", "in_progress", "passed", "failed", "blocked"}
    if status not in allowed_statuses:
        raise HTTPException(status_code=400, detail=f"Invalid status '{status}'. Allowed: {', '.join(allowed_statuses)}")

    if status == "passed":
        from app.modules.evidence.pass_policy import pass_eligibility
        from app.modules.evidence.models import ExecutionSession
        gate = pass_eligibility(db, assignment, cycle, db.get(ChecklistItem, assignment.item_id), user_id)
        latest = db.get(ExecutionSession, uuid.UUID(gate['session_id'])) if gate['session_id'] else None
        if not gate['allowed'] or not latest or latest.status != 'submitted':
            from app.modules.requirements.service import reject_decision
            reject_decision(db, 'tester_pass_rejected', user_id, cycle, 400, gate['reason'], assignment.id)

    assignment.status = status
    if notes is not None:
        assignment.notes = notes
    assignment.updated_at = utc_now()

    db.add(assignment)
    if status == 'passed':
        from app.modules.requirements.service import record_decision
        record_decision(db, 'tester_attested', user_id, cycle, assignment.id,
                        result='passed', session_id=gate['session_id'], build_id=cycle.build_id)
    db.commit()
    db.refresh(assignment)
    return assignment

def calculate_release_metrics(db: Session, release_id: uuid.UUID) -> Dict[str, Any]:
    cycle = db.get(ReleaseCycle, release_id)
    if not cycle:
        raise HTTPException(status_code=404, detail="Release cycle not found")

    cl_version = db.exec(
        select(ChecklistVersion).where(ChecklistVersion.release_id == release_id, ChecklistVersion.is_published)
    ).first()

    items = db.exec(
        select(ChecklistItem).where(ChecklistItem.checklist_version_id == cl_version.id)
    ).all() if cl_version else []

    assignments = db.exec(
        select(Assignment).where(Assignment.release_id == release_id, Assignment.status != "removed")
    ).all()

    total_items = len(items)
    mandatory_items = [item for item in items if item.is_mandatory]

    # Strict check: Unassigned mandatory checklist items block readiness (FUNC-010)
    assigned_item_ids = {a.item_id for a in assignments}
    unassigned_mandatory = [item for item in mandatory_items if item.id not in assigned_item_ids]

    required_assignments = [a for a in assignments if a.is_required]
    completed_assignments = [a for a in required_assignments if a.status in {"passed", "failed"}]
    passed_assignments = [a for a in required_assignments if a.status == "passed"]
    failed_assignments = [a for a in required_assignments if a.status == "failed"]
    blocked_assignments = [a for a in required_assignments if a.status == "blocked"]

    blocking_reasons: List[str] = []

    if cycle.status == "awaiting_requirements":
        blocking_reasons.append("Awaiting approved requirements document")
    elif not cl_version or not cl_version.is_published:
        blocking_reasons.append("Checklist is not yet published by Business Analyst")
    elif total_items == 0:
        blocking_reasons.append("Release checklist contains zero criteria")
    elif len(unassigned_mandatory) > 0:
        keys_str = ", ".join(i.criterion_key for i in unassigned_mandatory)
        blocking_reasons.append(f"{len(unassigned_mandatory)} mandatory checklist item(s) have no tester assigned ({keys_str})")
    elif len(required_assignments) == 0:
        blocking_reasons.append("Zero business testers assigned to required criteria")
    else:
        untested = len(required_assignments) - len(passed_assignments)
        if untested > 0:
            blocking_reasons.append(f"{untested} required test confirmation(s) outstanding")
        if len(failed_assignments) > 0:
            blocking_reasons.append(f"{len(failed_assignments)} test(s) failed with defect reports")
        if len(blocked_assignments) > 0:
            blocking_reasons.append(f"{len(blocked_assignments)} test(s) marked blocked by environment issues")

    from app.modules.signoff.engine import evaluate_readiness_gate
    from app.modules.requirements.models import Document, DocumentVersion, AcceptanceCriterion

    gate_ready, gate_blockers, gate_metrics = evaluate_readiness_gate(db, release_id)
    for b in gate_blockers:
        if b not in blocking_reasons:
            blocking_reasons.append(b)

    is_ready = gate_ready and len(blocking_reasons) == 0

    # Calculate coverage strictly against authoritative approved baseline (FUNC-010)
    doc_ver = None
    if cycle.document_version_id:
        doc_ver = db.get(DocumentVersion, cycle.document_version_id)
    if not doc_ver:
        doc_ver = db.exec(
            select(DocumentVersion)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(Document.project_id == cycle.project_id, DocumentVersion.is_approved == True)
            .order_by(DocumentVersion.version_number.desc(), DocumentVersion.created_at.desc())
        ).first()

    baseline_mandatory_keys = set()
    if doc_ver:
        if doc_ver.criteria_snapshot and isinstance(doc_ver.criteria_snapshot, list):
            for c in doc_ver.criteria_snapshot:
                if isinstance(c, dict) and c.get("is_mandatory", True) and c.get("key"):
                    baseline_mandatory_keys.add(c["key"])
        crits = db.exec(
            select(AcceptanceCriterion).where(AcceptanceCriterion.document_id == doc_ver.document_id)
        ).all()
        for c in crits:
            if c.is_mandatory and c.key:
                baseline_mandatory_keys.add(c.key)

    total_baseline_mandatory = len(baseline_mandatory_keys) if baseline_mandatory_keys else len(mandatory_items)
    checklist_mandatory_covered = len({item.criterion_key for item in mandatory_items if item.criterion_key in baseline_mandatory_keys}) if baseline_mandatory_keys else len(mandatory_items)

    return {
        "release_id": str(cycle.id),
        "build_id": cycle.build_id,
        "environment": cycle.environment,
        "status": cycle.status,
        "deadline": cycle.deadline.isoformat() if cycle.deadline else None,
        "is_ready_for_approval": is_ready,
        "blocking_reasons": blocking_reasons,
        "criteria_coverage": {
            "covered": checklist_mandatory_covered,
            "total_mandatory": total_baseline_mandatory,
            "covered_total": total_items,
            "total_items": total_items,
        },
        "tester_completion": {
            "passed": len(passed_assignments),
            "completed": len(completed_assignments),
            "total_required": len(required_assignments),
            "failed": len(failed_assignments),
            "blocked": len(blocked_assignments),
            "completion_percentage": (len(completed_assignments) / len(required_assignments) * 100) if required_assignments else 0.0,
            "pass_percentage": (len(passed_assignments) / len(required_assignments) * 100) if required_assignments else 0.0,
        },
        "unresolved_issues_count": len(failed_assignments),
    }
