"""Organization-scoped UAT assurance policy configuration and enforcement helpers."""
import uuid
from typing import Any, Dict

from fastapi import HTTPException
from sqlmodel import Session, select

from app.models import User
from .models import AuditEvent, Organization
from .service import audit

ASSURANCE_LEVELS = ("L1", "L2", "L3", "L4")
ASSURANCE_TIER_RANK: Dict[str, int] = {
    "none": 0,
    "L1": 1,
    "L2": 2,
    "L3": 3,
    "L4": 4,
}

DEFAULT_ORG_UAT_POLICY: Dict[str, Any] = {
    "mandatory_min_assurance_level": "L2",
    "optional_min_assurance_level": "L1",
    "reduction_requires_owner_approval": False,
}


def get_organization_uat_policy(db: Session, org_id: uuid.UUID) -> Dict[str, Any]:
    """Return the persisted UAT assurance policy minimums for an organization."""
    latest = db.exec(
        select(AuditEvent)
        .where(
            AuditEvent.organization_id == org_id,
            AuditEvent.action == "organization_uat_policy_updated",
            AuditEvent.object_id == str(org_id),
        )
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
    ).first()

    policy = dict(DEFAULT_ORG_UAT_POLICY)
    if latest and isinstance(latest.details, dict):
        mand = latest.details.get("mandatory_min_assurance_level")
        opt = latest.details.get("optional_min_assurance_level")
        owner_req = latest.details.get("reduction_requires_owner_approval")
        if mand in ("L2", "L3", "L4"):
            policy["mandatory_min_assurance_level"] = mand
        if opt in ASSURANCE_LEVELS:
            policy["optional_min_assurance_level"] = opt
        if isinstance(owner_req, bool):
            policy["reduction_requires_owner_approval"] = owner_req

    # Enforce hard safety floor: mandatory criteria can never accept L1 self-reporting.
    if ASSURANCE_TIER_RANK.get(policy["mandatory_min_assurance_level"], 0) < ASSURANCE_TIER_RANK["L2"]:
        policy["mandatory_min_assurance_level"] = "L2"

    return policy


def effective_minimum_for_item(policy: Dict[str, Any], is_mandatory: bool) -> str:
    """Resolve the minimum allowed assurance tier for a checklist item."""
    if is_mandatory:
        configured = policy.get("mandatory_min_assurance_level", "L2")
        return configured if ASSURANCE_TIER_RANK.get(configured, 0) >= ASSURANCE_TIER_RANK["L2"] else "L2"
    configured_opt = policy.get("optional_min_assurance_level", "L1")
    return configured_opt if configured_opt in ASSURANCE_LEVELS else "L1"


def update_organization_uat_policy(
    db: Session,
    org: Organization,
    actor: User,
    mandatory_min: str,
    optional_min: str,
    reduction_requires_owner_approval: bool = False,
) -> Dict[str, Any]:
    """Validate and persist updated organization UAT assurance minimums via audit history."""
    if mandatory_min not in ("L2", "L3", "L4"):
        raise HTTPException(
            status_code=422,
            detail="Mandatory criteria require at least L2 assurance under AcceptIQ organization policy.",
        )
    if optional_min not in ASSURANCE_LEVELS:
        raise HTTPException(
            status_code=422,
            detail="Unsupported optional criterion minimum assurance level.",
        )

    audit(
        db,
        "organization_uat_policy_updated",
        actor,
        org=org.id,
        object_id=org.id,
        mandatory_min_assurance_level=mandatory_min,
        optional_min_assurance_level=optional_min,
        reduction_requires_owner_approval=bool(reduction_requires_owner_approval),
    )
    db.commit()
    return get_organization_uat_policy(db, org.id)
