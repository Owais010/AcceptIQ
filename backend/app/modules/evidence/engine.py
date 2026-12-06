import re
import ast
import operator
from typing import Dict, Any, List, Tuple, Optional
from app.modules.evidence.models import ExecutionSession, EvidenceEvent, EvidenceArtifact

SAFE_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.USub: operator.neg,
}

def eval_safe_expr(node: ast.AST, variables: Dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return eval_safe_expr(node.body, variables)
    elif isinstance(node, ast.Constant):
        return node.value
    elif isinstance(node, ast.Name):
        if node.id.startswith("_"):
            raise ValueError(f"Private identifier '{node.id}' is not permitted in expression")
        if node.id in variables:
            return variables[node.id]
        if node.id.lower() == "true":
            return True
        if node.id.lower() == "false":
            return False
        raise ValueError(f"Unknown identifier '{node.id}' in expression")
    elif isinstance(node, ast.BinOp):
        op_type = type(node.op)
        if op_type in SAFE_OPERATORS:
            left = eval_safe_expr(node.left, variables)
            right = eval_safe_expr(node.right, variables)
            return SAFE_OPERATORS[op_type](left, right)
        raise ValueError(f"Unsupported binary operator: {op_type}")
    elif isinstance(node, ast.UnaryOp):
        op_type = type(node.op)
        if op_type in SAFE_OPERATORS:
            return SAFE_OPERATORS[op_type](eval_safe_expr(node.operand, variables))
        raise ValueError(f"Unsupported unary operator: {op_type}")
    raise ValueError(f"Unsupported expression node: {type(node)}")

def parse_predicate_token(val_str: str, payload: Optional[Dict[str, Any]] = None) -> Any:
    val_str = val_str.strip()
    if val_str.lower() == "true":
        return True
    if val_str.lower() == "false":
        return False
    if val_str.startswith("'") and val_str.endswith("'"):
        return val_str[1:-1]
    if val_str.startswith('"') and val_str.endswith('"'):
        return val_str[1:-1]
    if payload:
        try:
            tree = ast.parse(val_str, mode="eval")
            return eval_safe_expr(tree, payload)
        except Exception:
            pass
    try:
        if "." in val_str:
            return float(val_str)
        return int(val_str)
    except ValueError:
        return val_str

def evaluate_simple_condition(field: str, op: str, expected_val: Any, payload: Dict[str, Any]) -> bool:
    actual_val = payload.get(field)
    if actual_val is None:
        return False

    if op in ("==", "eq"):
        return actual_val == expected_val
    elif op in ("!=", "ne"):
        return actual_val != expected_val
    elif op in (">", "gt"):
        return actual_val > expected_val
    elif op in (">=", "gte"):
        return actual_val >= expected_val
    elif op in ("<", "lt"):
        return actual_val < expected_val
    elif op in ("<=", "lte"):
        return actual_val <= expected_val
    elif op in ("in",):
        return actual_val in expected_val
    return False

def evaluate_predicate_string(predicate_str: str, payload: Dict[str, Any]) -> bool:
    """
    Evaluates a deterministic rule predicate against event payload attributes.
    Supports:
      - Compound AND clauses: "field1 == val1 AND field2 == val2"
      - Compound OR branches with grouping: "(cond1 AND cond2) OR (cond3 AND cond4)"
      - Comparison operators: ==, !=, >, >=, <, <=, in
    """
    if not predicate_str or not predicate_str.strip() or len(predicate_str) > 1000:
        return False

    # Split by OR branches (at least one branch must satisfy)
    or_branches = [b.strip() for b in predicate_str.split(" OR ")]
    if len(or_branches) > 25:
        return False
    for branch in or_branches:
        # Strip enclosing parentheses if present
        clean_branch = branch
        if clean_branch.startswith("(") and clean_branch.endswith(")"):
            clean_branch = clean_branch[1:-1].strip()

        clauses = [c.strip() for c in clean_branch.split(" AND ")]
        if len(clauses) > 25:
            return False
        branch_passed = True
        for clause in clauses:
            clean_clause = clause.strip("()")
            # Match pattern: field (==|!=|>=|<=|>|<) value (reject leading underscore internal names)
            match = re.match(r"^([a-zA-Z][a-zA-Z0-9_]*)\s*(==|!=|>=|<=|>|<)\s*(.+)$", clean_clause)
            if not match:
                branch_passed = False
                break
            field, op, val_raw = match.groups()
            expected_val = parse_predicate_token(val_raw, payload)
            if not evaluate_simple_condition(field, op, expected_val, payload):
                branch_passed = False
                break
        if branch_passed:
            return True
    return False

def check_meaningful_browser_context(browser_events: List[EvidenceEvent]) -> bool:
    """
    Ensures browser events represent actual meaningful user actions rather than
    identical dummy pings or arbitrary empty events.
    Requires at least 3 interactions with distinct actions or targets and valid contextual UI operations.
    """
    if len(browser_events) < 3:
        return False
    distinct_actions = set()
    distinct_targets = set()
    valid_interactions = 0
    for e in browser_events:
        payload = e.payload if isinstance(e.payload, dict) else {}
        action = str(payload.get("action") or payload.get("type") or e.event_type or "").lower().strip()
        target = str(payload.get("target") or payload.get("selector") or payload.get("path") or "").strip()
        if action:
            distinct_actions.add(action)
        if target:
            distinct_targets.add(target)
        if action or target:
            valid_interactions += 1
    # Require at least 3 valid interactions AND diversity (multiple actions or distinct targets)
    return valid_interactions >= 3 and (len(distinct_actions) >= 2 or len(distinct_targets) >= 2)

def check_meaningful_rrweb(events: List[EvidenceEvent], session_id: Optional[Any] = None) -> bool:
    """
    Ensures an rrweb replay stream is genuinely present with valid recorded events,
    rejecting empty markers, zero-event batches, and non-conforming fake payloads.
    """
    def valid_stream(stream):
        if not isinstance(stream, list) or len(stream) < 2:
            return False
        full_snapshot = False
        for event in stream:
            if (not isinstance(event, dict) or type(event.get('type')) is not int
                    or event['type'] not in range(7) or not isinstance(event.get('data'), dict)
                    or type(event.get('timestamp')) not in (int, float)):
                return False
            if event['type'] == 2:
                node = event['data'].get('node')
                if (isinstance(node, dict) and node.get('type') == 0
                        and isinstance(node.get('id'), int)
                        and isinstance(node.get('childNodes'), list) and node['childNodes']):
                    full_snapshot = True
        return full_snapshot

    markers = [e for e in events if (session_id is None or e.session_id == session_id)
               and e.trust_tier == 'browser_untrusted'
               and (e.source == 'browser_rrweb' or e.event_type == 'rrweb.batch_recorded')]
    if not markers:
        return False
    if session_id:
        from app.core.config import settings
        from app.core.storage import BUCKET_EVIDENCE, storage
        import json
        rrweb_file = settings.get_evidence_storage_dir() / f"rrweb_{session_id}.json"
        if rrweb_file.exists():
            try:
                return valid_stream(json.loads(rrweb_file.read_text(encoding='utf-8')))
            except (OSError, ValueError):
                return False
        if storage.is_supabase_enabled:
            try:
                raw_bytes, _ = storage.download_file(f"supabase://{BUCKET_EVIDENCE}/rrweb/{session_id}.json")
                return valid_stream(json.loads(raw_bytes.decode('utf-8')))
            except (FileNotFoundError, OSError, ValueError):
                pass
    # Inline persisted content is supported, but a count alone is never replay.
    return any(valid_stream(e.payload.get('events')) for e in markers if isinstance(e.payload, dict))

def evaluate_session_evidence(
    session: ExecutionSession,
    min_required_level: str,
    verification_rule: Optional[Dict[str, Any]],
    events: List[EvidenceEvent],
    artifacts: List[EvidenceArtifact],
    tester_attestation: Optional[str] = "passed"
) -> Tuple[str, str, str]:
    """
    Evaluates evidence for an execution session deterministically.
    Returns: (achieved_level, verification_status, reason)
    Verification statuses:
      - verified: Satisfies policy and matches expected outcome
      - inconsistent: Contradictory outcome observed (verified defect)
      - insufficient: Evidence below required policy level
      - no_evidence: Zero evidence submitted
    """
    if not events and not artifacts:
        if min_required_level == "L1":
            if tester_attestation == "passed":
                return ("L1", "verified", "Explicit self-reported attestation accepted under L1 policy with zero artifact/event overhead.")
            else:
                return ("L1", "insufficient", f"Explicit self-reported attestation rejected: tester reported status '{tester_attestation}'.")
        return ("none", "no_evidence", "No evidence recorded for this session.")

    reviewed_artifacts = [a for a in artifacts if getattr(a, "is_reviewed", False)]
    has_reviewed_artifacts = len(reviewed_artifacts) > 0
    browser_events = [e for e in events if e.trust_tier == "browser_untrusted"]
    has_browser_events = len(browser_events) > 0

    # Meaningful replay context requires non-empty rrweb stream (>= 2 events) or multi-action interactions (>= 3 distinct)
    has_rrweb = check_meaningful_rrweb(events, session.id)
    has_replay_context = has_rrweb or check_meaningful_browser_context(browser_events)

    backend_events = [e for e in events if e.trust_tier == "authenticated_backend"]

    # Check for L4 trusted backend outcome
    if min_required_level == "L4":
        if not verification_rule or not verification_rule.get("trusted_event"):
            fallback_lvl = "L3" if (has_browser_events and has_replay_context and session.consent_given) else ("L2" if has_reviewed_artifacts else "L1")
            return (fallback_lvl, "insufficient", "Missing or invalid verification rule configuration for L4 verification.")
        predicate = (verification_rule.get("predicate") or "").strip()
        if not predicate:
            return ("L4", "insufficient", "Deterministic verification rule requires a non-empty predicate to verify L4 outcome.")

    if verification_rule and "trusted_event" in verification_rule:
        raw_trusted = verification_rule["trusted_event"]
        if isinstance(raw_trusted, list):
            target_types = {t.strip() for t in raw_trusted if isinstance(t, str) and t.strip()}
        else:
            target_types = {t.strip() for t in str(raw_trusted).split(",") if t.strip()}

        predicate = (verification_rule.get("predicate") or "").strip()

        if not predicate:
            return ("L4", "insufficient", "Deterministic verification rule requires a non-empty predicate to verify L4 outcome.")

        matching_events = [
            e for e in backend_events
            if e.session_id == session.id and isinstance(e.payload, dict)
            and e.event_type in target_types and e.payload.get("build_id") == session.build_id
        ]

        if not matching_events:
            # Check if there is an event with a different build ID
            wrong_build_events = [e for e in backend_events if e.event_type in target_types]
            if wrong_build_events:
                fallback_lvl = "L3" if (has_browser_events and has_replay_context and session.consent_given) else ("L2" if has_reviewed_artifacts else "L1")
                return (fallback_lvl, "insufficient", f"Authenticated event received with mismatched build ID ({wrong_build_events[0].payload.get('build_id')} vs session {session.build_id}). Cannot satisfy L4.")

            # If L4 was required but not received
            if min_required_level == "L4":
                fallback_lvl = "L3" if (has_browser_events and has_replay_context and session.consent_given) else ("L2" if has_reviewed_artifacts else "L1")
                event_desc = "/".join(sorted(target_types))
                return (fallback_lvl, "insufficient", f"Required L4 authenticated event '{event_desc}' was not received from staging backend.")

        # Evaluate ALL matching events for contradictions
        if matching_events:
            contradictory_events = []
            passing_events = []
            malformed_events = []
            for evt in matching_events:
                payload = evt.payload.get("attributes", {})
                required_attributes = verification_rule.get("required_attributes", [])
                if (not isinstance(payload, dict) or not isinstance(required_attributes, list)
                        or any(not isinstance(name, str) or name not in payload for name in required_attributes)):
                    malformed_events.append(evt)
                    continue
                # Monetary evidence uses integer minor units; bool is not a monetary integer.
                if any(name.endswith('_minor') and type(value) is not int for name, value in payload.items()):
                    malformed_events.append(evt)
                    continue
                try:
                    passed = evaluate_predicate_string(predicate, payload)
                except (TypeError, ValueError, ZeroDivisionError, OverflowError):
                    malformed_events.append(evt)
                    continue
                if passed:
                    passing_events.append(evt)
                else:
                    contradictory_events.append((evt, payload))

            if contradictory_events:
                bad_evt, bad_payload = contradictory_events[0]
                return ("L4", "inconsistent", f"Verified contradictory outcome observed in '{bad_evt.event_type}': payload attributes {bad_payload} violated rule: '{predicate}'.")

            if malformed_events:
                return ("L1", "insufficient", "Authenticated outcome has missing required attributes or invalid attribute types; event receipt alone does not verify the requirement.")

            if passing_events:
                good_evt = passing_events[0]
                return ("L4", "verified", f"Authenticated backend event '{good_evt.event_type}' verified against deterministic rule: '{predicate}'.")

    # Check L3 session-supported
    if has_browser_events:
        if not session.consent_given:
            return ("L1", "insufficient", "Browser events recorded without tester consent cannot satisfy L3 assurance.")
        if not has_replay_context:
            fallback_lvl = "L2" if has_reviewed_artifacts else "L1"
            return (fallback_lvl, "insufficient", "Single browser event without session replay or interaction context does not meet L3 assurance.")

        # Require explicit approved verification rule for L3 qualification when configured
        if min_required_level == "L3" and verification_rule is not None:
            if isinstance(verification_rule, dict):
                if verification_rule.get("requires_ba_review", False) and not verification_rule.get("activated", False):
                    return ("L1", "insufficient", "Heuristic verification rule requires Business Analyst review and activation before L3 qualification.")

        generic_tokens = {
            "click", "input", "change", "submit", "focus", "blur", "page_view", "dom_event",
            "user", "action", "step", "verified", "completed", "interaction",
            "interaction_completed", "step_verified", "event", "browser", "target", "selector", "path",
        }
        non_rrweb_events = [
            e for e in browser_events
            if getattr(e, "source", None) != "browser_rrweb" and e.event_type != "rrweb.batch_recorded"
        ]

        # Prevent generic or unrelated browser interactions from qualifying:
        # If verification rule specifies an expected event/target, verify a real non-rrweb browser event matches it
        if verification_rule and isinstance(verification_rule, dict):
            expected_event = (verification_rule.get("event") or verification_rule.get("target_event") or verification_rule.get("action") or "").strip().lower()
            if expected_event:
                if min_required_level == "L3" and expected_event in {
                    "click", "input", "change", "submit", "page_view", "dom_event", "user.action", "browser.event", "action", "event"
                }:
                    return ("L1", "insufficient", f"Generic interaction rule '{expected_event}' cannot verify business workflow execution at L3.")

                domain = expected_event.split(".")[0] if "." in expected_event else expected_event
                domain_keywords = {domain} - generic_tokens
                if domain in ("commerce", "retail", "shop", "order", "cart", "checkout"):
                    domain_keywords.update({"cart", "checkout", "buy", "coupon", "order", "price", "item", "product", "prod", "shop", "catalog", "add-to-cart"})
                elif domain in ("promotion", "coupon", "discount"):
                    domain_keywords.update({"promotion", "promo", "coupon", "discount", "save10", "welcome10"})
                elif domain in ("financial", "payment", "billing"):
                    domain_keywords.update({"payment", "pay", "card", "billing", "invoice", "refund", "fee", "transfer"})
                elif domain in ("document", "reporting", "export"):
                    domain_keywords.update({"doc", "report", "download", "export", "pdf", "file", "print"})

                suffix_token = expected_event.split(".")[-1].strip()
                related_found = False
                for e in non_rrweb_events:
                    e_type = (e.event_type or "").lower().strip()
                    payload = e.payload if isinstance(e.payload, dict) else {}
                    p_action = str(payload.get("action") or payload.get("type") or payload.get("event") or "").lower().strip()
                    p_target = str(payload.get("target") or payload.get("selector") or payload.get("path") or "").lower().strip()
                    text = f"{e_type} {p_action} {p_target}"
                    exact_hit = (e_type == expected_event or p_action == expected_event)
                    suffix_hit = bool(suffix_token and suffix_token not in generic_tokens and suffix_token in text)
                    domain_hit = any(kw in text for kw in domain_keywords)
                    if exact_hit or suffix_hit or domain_hit:
                        related_found = True
                        break
                if not related_found:
                    return ("L1", "insufficient", f"Recorded browser interactions are unrelated to required rule event '{expected_event}'.")

            req_targets = verification_rule.get("required_targets")
            if isinstance(req_targets, list) and req_targets:
                observed_targets = " ".join(
                    f"{(e.payload or {}).get('target', '')} {(e.payload or {}).get('selector', '')} {(e.payload or {}).get('path', '')}"
                    for e in non_rrweb_events if isinstance(e.payload, dict)
                ).lower()
                missing_targets = [str(t) for t in req_targets if str(t).strip().lower() not in observed_targets]
                if missing_targets:
                    return ("L1", "insufficient", f"Required workflow interaction targets not observed: {', '.join(missing_targets)}.")

        # Ensure genuine consented rrweb DOM replay stream for L3 (browser pings alone never suffice)
        if not has_rrweb and min_required_level == "L3":
            fallback_lvl = "L2" if has_reviewed_artifacts else "L1"
            return (fallback_lvl, "insufficient", "L3 assurance requires a genuine consented browser DOM recording (rrweb replay stream).")

        if min_required_level == "L3" and tester_attestation in ("failed", "blocked"):
            return ("L3", "insufficient", f"Consented L3 recording cannot satisfy verification when human tester reported '{tester_attestation}'.")

        if min_required_level in ("L1", "L2", "L3"):
            return (
                "L3",
                "verified",
                "Consented rrweb recording and relevant browser interactions captured for L3 policy; explicit human verification is required for outcome pass (L3 does not independently prove backend calculation).",
            )
        return ("L3", "insufficient", f"Achieved L3 session recording, but policy requires {min_required_level} outcome verification.")

    # Check L2 artifact-supported
    if artifacts:
        if not has_reviewed_artifacts:
            return ("L1", "insufficient", f"{len(artifacts)} artifact(s) uploaded but none have undergone required QA/lead review.")

        if min_required_level in ("L1", "L2"):
            return ("L2", "verified", f"{len(reviewed_artifacts)} artifact(s) uploaded, hash-verified, and reviewed.")
        return ("L2", "insufficient", f"Achieved L2 reviewed artifact support, but policy requires {min_required_level}.")

    # Fallback L1 self-reported
    if min_required_level == "L1":
        if tester_attestation == "passed":
            return ("L1", "verified", "Explicit self-reported attestation accepted under L1 policy.")
        return ("L1", "insufficient", f"Explicit self-reported attestation rejected: tester reported '{tester_attestation}'.")
    return ("L1", "insufficient", f"Self-reported only. Policy strictly requires {min_required_level} independent evidence.")
