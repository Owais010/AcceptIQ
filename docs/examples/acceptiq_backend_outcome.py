"""Reference Server-to-Server L4 backend outcome emitter for customer staging apps."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.request
from typing import Any, Dict


def send_acceptiq_backend_outcome(
    *,
    acceptiq_api_url: str,
    signing_secret: str,
    session_id: str,
    event_id: str,
    event_type: str,
    build_id: str,
    operation_id: str,
    attributes: Dict[str, Any],
    timeout_seconds: float = 10.0,
) -> Dict[str, Any]:
    """Sign and emit an L4 authenticated backend outcome using canonical HMAC-SHA256."""
    body_obj = {
        "session_id": session_id,
        "event_id": event_id,
        "event_type": event_type,
        "build_id": build_id,
        "operation_id": operation_id,
        "attributes": attributes,
    }
    # Serialize once; AcceptIQ verifies HMAC over exact raw request bytes.
    raw_body = json.dumps(body_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ts = int(time.time())
    canonical = f"{ts}.{raw_body.decode('utf-8')}".encode("utf-8")
    sig_hex = hmac.new(signing_secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()

    url = f"{acceptiq_api_url.rstrip('/')}/api/v1/integrations/evidence/outcome"
    req = urllib.request.Request(
        url,
        data=raw_body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Backend-Timestamp": str(ts),
            "X-Backend-Signature": f"t={ts},v1={sig_hex}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
        return json.loads(resp.read().decode("utf-8"))
