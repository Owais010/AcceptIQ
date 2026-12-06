import hmac
import hashlib
import time
from typing import List, Tuple, Optional

def compute_backend_signature(payload_bytes: bytes, secret: str, timestamp: int) -> str:
    """
    Computes canonical HMAC-SHA256 signature over f"{timestamp}.{body}".
    """
    canonical = f"{timestamp}.{payload_bytes.decode('utf-8', errors='replace')}"
    return hmac.new(secret.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()

def verify_backend_signature(
    raw_body: bytes,
    signature_header: Optional[str],
    timestamp_header: Optional[str],
    secrets: List[str],
    tolerance_seconds: int = 300
) -> Tuple[bool, Optional[str]]:
    """
    Verifies canonical HMAC-SHA256 signature with replay protection and key rotation.
    Supports:
      1) 't=<timestamp>,v1=<sig>' (Stripe / GitHub style)
      2) '<sig>' with 'X-Backend-Timestamp' header
    """
    if not signature_header:
        return False, "Missing X-Backend-Signature header"

    timestamp_val: Optional[int] = None
    sig_val: Optional[str] = None

    if "t=" in signature_header and "v1=" in signature_header:
        parts = dict(item.split("=", 1) for item in signature_header.split(",") if "=" in item)
        try:
            timestamp_val = int(parts.get("t", "0"))
        except ValueError:
            return False, "Malformed timestamp in signature header"
        sig_val = parts.get("v1")
    else:
        sig_val = signature_header.strip()
        if timestamp_header:
            try:
                timestamp_val = int(timestamp_header.strip())
            except ValueError:
                return False, "Malformed X-Backend-Timestamp header"

    if timestamp_val is None:
        return False, "Missing timestamp for replay protection (provide in X-Backend-Timestamp or t= in signature header)"

    current_time = int(time.time())
    if abs(current_time - timestamp_val) > tolerance_seconds:
        return False, f"Request timestamp expired or outside tolerance window ({abs(current_time - timestamp_val)}s > {tolerance_seconds}s)"

    canonical_payload = f"{timestamp_val}.{raw_body.decode('utf-8', errors='replace')}".encode("utf-8")

    # Filter non-empty secrets
    valid_secrets = [s for s in secrets if s and s.strip()]
    if not valid_secrets:
        return False, "No valid signing secrets configured for target project/environment"

    for secret in valid_secrets:
        expected = hmac.new(secret.encode("utf-8"), canonical_payload, hashlib.sha256).hexdigest()
        if hmac.compare_digest(expected, sig_val):
            return True, None

    return False, "Invalid signature: HMAC comparison failed across configured keys"
