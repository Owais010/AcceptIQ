import uuid
import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from sqlmodel import Session, select
from app.core.config import settings
from app.modules.requirements.models import AIQuotaLedger

logger = logging.getLogger(__name__)

class AIQuotaExhaustedError(Exception):
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.details = details or {}


def get_utc_date_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _get_or_create_ledger(db: Session, org_id: uuid.UUID, period: str) -> AIQuotaLedger:
    ledger = db.exec(
        select(AIQuotaLedger)
        .where(AIQuotaLedger.organization_id == org_id, AIQuotaLedger.period == period)
        .with_for_update()
    ).first()

    if not ledger:
        ledger = AIQuotaLedger(
            organization_id=org_id,
            period=period,
            requests_completed=0,
            requests_reserved=0,
            neurons_consumed=0,
            neurons_reserved=0,
            tokens_input=0,
            tokens_output=0,
        )
        db.add(ledger)
        db.flush()
    return ledger


def _get_global_usage(db: Session, org_period: str) -> tuple[int, int]:
    """
    Computes global free-tier pool consumption and reservations across all tenant organizations.
    Uses aggregate summation over org ledgers to strictly preserve database foreign key constraints.
    """
    rows = db.exec(
        select(AIQuotaLedger).where(AIQuotaLedger.period == org_period)
    ).all()
    consumed = sum(r.neurons_consumed for r in rows)
    reserved = sum(r.neurons_reserved for r in rows)
    return consumed, reserved


def check_and_reserve_quota(
    db: Session,
    org_id: uuid.UUID,
    provider: str = "cloudflare",
    estimated_neurons: int = 150
) -> Dict[str, Any]:
    """
    Atomically verifies both global free-tier limits (10,000 Neurons/day)
    and per-organization daily limits. Prevents concurrent requests
    from exceeding reserved usage budgets.
    """
    today = get_utc_date_str()
    org_period = f"org-{today}"

    # 1. Global Quota Check (Cloudflare Workers AI Free Tier: 10,000 Neurons/day)
    global_consumed, global_reserved = _get_global_usage(db, org_period)
    global_projected = global_consumed + global_reserved + estimated_neurons
    global_limit = settings.AI_GLOBAL_DAILY_NEURONS_LIMIT

    if global_projected > global_limit:
        remaining = max(0, global_limit - (global_consumed + global_reserved))
        raise AIQuotaExhaustedError(
            f"Global Cloudflare Workers AI free-tier quota (10,000 Neurons/day) reached. "
            f"Currently {global_consumed} used, {global_reserved} reserved. "
            f"Allocation resets at 00:00 UTC.",
            details={
                "scope": "global",
                "remaining_neurons": remaining,
                "daily_limit": global_limit,
                "resets_at": "00:00 UTC"
            }
        )

    # 2. Per-Organization Quota Check
    org_ledger = _get_or_create_ledger(db, org_id, org_period)
    org_req_limit = settings.AI_ORG_DAILY_REQUESTS_LIMIT
    org_neuron_limit = settings.AI_ORG_DAILY_NEURONS_LIMIT

    if (org_ledger.requests_completed + org_ledger.requests_reserved + 1) > org_req_limit:
        raise AIQuotaExhaustedError(
            f"Organization daily AI request limit ({org_req_limit} requests/day) reached. Resets at 00:00 UTC.",
            details={
                "scope": "organization",
                "remaining_requests": 0,
                "daily_limit": org_req_limit,
                "resets_at": "00:00 UTC"
            }
        )

    if (org_ledger.neurons_consumed + org_ledger.neurons_reserved + estimated_neurons) > org_neuron_limit:
        remaining = max(0, org_neuron_limit - (org_ledger.neurons_consumed + org_ledger.neurons_reserved))
        raise AIQuotaExhaustedError(
            f"Organization daily AI neuron budget ({org_neuron_limit} Neurons/day) reached. Resets at 00:00 UTC.",
            details={
                "scope": "organization",
                "remaining_neurons": remaining,
                "daily_limit": org_neuron_limit,
                "resets_at": "00:00 UTC"
            }
        )

    # 3. Reserve Quota Atomically on Org Ledger
    org_ledger.neurons_reserved += estimated_neurons
    org_ledger.requests_reserved += 1

    db.add(org_ledger)
    db.commit()

    return {
        "estimated_neurons": estimated_neurons,
        "global_remaining": global_limit - (global_consumed + global_reserved + estimated_neurons),
        "org_remaining_requests": org_req_limit - (org_ledger.requests_completed + org_ledger.requests_reserved)
    }


def commit_quota(
    db: Session,
    org_id: uuid.UUID,
    provider: str = "cloudflare",
    actual_neurons: int = 150,
    tokens_in: int = 0,
    tokens_out: int = 0,
    estimated_neurons: int = 150
) -> None:
    """
    Finalizes actual compute usage after a successful inference run.
    Releases the reservation and records consumed neurons and tokens.
    """
    today = get_utc_date_str()
    org_period = f"org-{today}"

    try:
        org_ledger = _get_or_create_ledger(db, org_id, org_period)
        org_ledger.neurons_reserved = max(0, org_ledger.neurons_reserved - estimated_neurons)
        org_ledger.requests_reserved = max(0, org_ledger.requests_reserved - 1)
        org_ledger.neurons_consumed += actual_neurons
        org_ledger.requests_completed += 1
        org_ledger.tokens_input += tokens_in
        org_ledger.tokens_output += tokens_out
        db.add(org_ledger)
        db.commit()
    except Exception as e:
        logger.warning(f"Failed to commit AI quota: {e}")
        db.rollback()


def release_quota(
    db: Session,
    org_id: uuid.UUID,
    provider: str = "cloudflare",
    estimated_neurons: int = 150
) -> None:
    """
    Releases reserved budget if inference failed, timed out, or was canceled.
    """
    today = get_utc_date_str()
    org_period = f"org-{today}"

    try:
        org_ledger = _get_or_create_ledger(db, org_id, org_period)
        org_ledger.neurons_reserved = max(0, org_ledger.neurons_reserved - estimated_neurons)
        org_ledger.requests_reserved = max(0, org_ledger.requests_reserved - 1)
        db.add(org_ledger)
        db.commit()
    except Exception as e:
        logger.warning(f"Failed to release AI quota reservation: {e}")
        db.rollback()


def get_quota_status(db: Session, org_id: uuid.UUID) -> Dict[str, Any]:
    today = get_utc_date_str()
    org_period = f"org-{today}"

    global_consumed, global_reserved = _get_global_usage(db, org_period)
    global_used = global_consumed + global_reserved

    org_ledger = db.exec(
        select(AIQuotaLedger).where(AIQuotaLedger.organization_id == org_id, AIQuotaLedger.period == org_period)
    ).first()

    org_req_used = (org_ledger.requests_completed + org_ledger.requests_reserved) if org_ledger else 0
    org_neurons_used = (org_ledger.neurons_consumed + org_ledger.neurons_reserved) if org_ledger else 0

    return {
        "global_neurons_limit": settings.AI_GLOBAL_DAILY_NEURONS_LIMIT,
        "global_neurons_used": global_used,
        "global_neurons_remaining": max(0, settings.AI_GLOBAL_DAILY_NEURONS_LIMIT - global_used),
        "org_requests_limit": settings.AI_ORG_DAILY_REQUESTS_LIMIT,
        "org_requests_used": org_req_used,
        "org_requests_remaining": max(0, settings.AI_ORG_DAILY_REQUESTS_LIMIT - org_req_used),
        "org_neurons_limit": settings.AI_ORG_DAILY_NEURONS_LIMIT,
        "org_neurons_used": org_neurons_used,
        "org_neurons_remaining": max(0, settings.AI_ORG_DAILY_NEURONS_LIMIT - org_neurons_used),
        "quota_reset": "00:00 UTC"
    }
