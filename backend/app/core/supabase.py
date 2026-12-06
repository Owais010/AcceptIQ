import logging
import uuid
from typing import Any, Dict, Optional
import httpx
import jwt
from jwt import PyJWKClient
from sqlmodel import Session, select

from app.core.config import settings
from app.models import User
from app.modules.organizations.models import ActionToken, AuditEvent, Membership, Organization, ProjectRole, now

logger = logging.getLogger(__name__)

_jwks_client: Optional[PyJWKClient] = None


def get_jwks_client() -> Optional[PyJWKClient]:
    global _jwks_client
    if _jwks_client is None and settings.SUPABASE_URL:
        jwks_url = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/.well-known/jwks.json"
        _jwks_client = PyJWKClient(jwks_url, cache_jwk_set=True, lifespan=3600)
    return _jwks_client


def verify_supabase_token(token: str) -> Optional[Dict[str, Any]]:
    """
    Cryptographically verify incoming Supabase Auth JWT token
    against Supabase project's JWKS endpoint.
    Checks signature, algorithm (ES256), expiration, audience ('authenticated'), and issuer.
    """
    if not settings.SUPABASE_URL or not token:
        return None
    try:
        jwks = get_jwks_client()
        if not jwks:
            return None
        signing_key = jwks.get_signing_key_from_jwt(token)
        issuer = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1"
        payload = jwt.decode(
            token,
            signing_key.key,
            algorithms=["ES256", "RS256"],
            audience="authenticated",
            issuer=issuer,
            options={"verify_exp": True, "verify_aud": True, "verify_iss": True},
        )
        return payload
    except Exception as e:
        logger.debug(f"Supabase token verification failed: {e}")
        return None


def get_or_create_supabase_user(
    db: Session,
    payload: Dict[str, Any],
    organization_name: Optional[str] = None,
) -> User:
    """
    Given a verified Supabase JWT payload, map to an application User record.
    If the user does not exist, automatically creates it and sets up a default
    tenant organization with administrative membership, or joins an invited organization.
    """
    supabase_uid = str(payload.get("sub") or payload.get("id") or "").strip()
    email = str(payload.get("email", "")).lower().strip()
    user_metadata = payload.get("user_metadata", {}) or {}
    full_name = user_metadata.get("full_name") or user_metadata.get("name") or None

    user = None
    if supabase_uid:
        user = db.exec(select(User).where(User.supabase_uid == supabase_uid)).first()

    if not user and email:
        email_verified_flag = payload.get("email_verified")
        meta_verified_flag = user_metadata.get("email_verified")
        if email_verified_flag is False or meta_verified_flag is False:
            raise ValueError("Verified email is required before linking an existing account")
        user = db.exec(select(User).where(User.email == email)).first()
        if user and not user.supabase_uid:
            user.supabase_uid = supabase_uid
            db.add(user)
            db.commit()
            db.refresh(user)

    if not user:
        # Create user with primary key equal to Supabase UID when valid UUID
        try:
            user_id = uuid.UUID(supabase_uid)
        except (ValueError, TypeError):
            user_id = uuid.uuid4()

        user = User(
            id=user_id,
            email=email,
            full_name=full_name,
            supabase_uid=supabase_uid,
            is_active=True,
            is_superuser=False,
            hashed_password=None,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

    # Multi-tenant self-service isolation: Ensure user belongs to at least one organization
    existing_membership = db.exec(
        select(Membership).where(Membership.user_id == user.id, Membership.active == True)
    ).first()

    if not existing_membership:
        # Check if user has an active pending invitation to join an existing organization
        pending_invite = db.exec(
            select(ActionToken).where(
                ActionToken.email == user.email,
                ActionToken.kind == "invite",
                ActionToken.consumed == False,
                ActionToken.expires_at > now(),
            )
        ).first()

        if pending_invite and pending_invite.organization_id:
            org = db.get(Organization, pending_invite.organization_id)
            if org:
                mem = Membership(
                    organization_id=org.id,
                    user_id=user.id,
                    is_admin=False,
                    active=True,
                )
                db.add(mem)
                if pending_invite.project_id:
                    for role in (pending_invite.roles or []):
                        db.add(ProjectRole(project_id=pending_invite.project_id, user_id=user.id, role=role))
                pending_invite.consumed = True
                db.add(pending_invite)
                db.add(
                    AuditEvent(
                        action="membership.invite_auto_joined",
                        actor_id=user.id,
                        organization_id=org.id,
                        project_id=pending_invite.project_id,
                        object_id=str(user.id),
                        details={"email": user.email, "roles": pending_invite.roles},
                        created_at=now(),
                    )
                )
                db.commit()
                return user

        display_name = user.full_name or user.email.split("@")[0]
        final_org_name = organization_name.strip() if organization_name else f"{display_name}'s Workspace"
        org = Organization(name=final_org_name, owner_id=user.id)
        db.add(org)
        db.flush()

        mem = Membership(
            organization_id=org.id,
            user_id=user.id,
            is_admin=True,
            active=True,
        )
        db.add(mem)
        db.add(
            AuditEvent(
                action="organization.auto_created",
                actor_id=user.id,
                organization_id=org.id,
                object_id=str(org.id),
                details={"name": final_org_name, "reason": "first_login_provisioning"},
                created_at=now(),
            )
        )
        db.commit()

    return user


async def supabase_admin_create_user(
    email: str,
    password: str,
    full_name: Optional[str] = None,
    email_confirm: bool = True,
) -> Dict[str, Any]:
    """Call Supabase GoTrue Admin API to create a confirmed user without SMTP rate limits."""
    service_key = settings.SUPABASE_SERVICE_ROLE_KEY
    if not settings.SUPABASE_URL or not service_key:
        raise ValueError("Supabase URL and service role key required for admin user creation")

    url = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/admin/users"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
    }
    body = {
        "email": email.lower().strip(),
        "password": password,
        "email_confirm": email_confirm,
        "user_metadata": {"full_name": full_name} if full_name else {},
    }
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        resp = await client.post(url, json=body, headers=headers)
        if resp.status_code >= 400:
            error_data = resp.json()
            msg = error_data.get("msg") or error_data.get("message") or resp.text
            raise RuntimeError(f"Admin user creation failed: {msg}")
        return resp.json()


async def supabase_signup_api(
    email: str,
    password: str,
    full_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Call Supabase GoTrue Auth REST API to register a new user."""
    if not settings.SUPABASE_URL or not settings.SUPABASE_ANON_KEY:
        raise ValueError("Supabase configuration is not set")

    url = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/signup"
    headers = {
        "apikey": settings.SUPABASE_ANON_KEY,
        "Content-Type": "application/json",
    }
    redirect_url = f"{settings.FRONTEND_HOST.rstrip('/')}/login"
    body = {
        "email": email.lower().strip(),
        "password": password,
        "data": {"full_name": full_name} if full_name else {},
        "options": {
            "emailRedirectTo": redirect_url,
        },
    }

    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        resp = await client.post(url, json=body, headers=headers, params={"redirect_to": redirect_url})
        if resp.status_code >= 400:
            error_data = resp.json()
            msg = error_data.get("msg") or error_data.get("message") or resp.text
            if "rate limit" in msg.lower():
                raise RuntimeError(
                    "Supabase email rate limit exceeded. On Supabase Free Tier, the built-in email service is rate-limited to 3-4 emails/hour. "
                    "To enable high-volume delivery, configure custom Amazon SES SMTP in Supabase Project Settings > Authentication > SMTP Settings."
                )
            raise RuntimeError(f"Registration failed: {msg}")
        return resp.json()


async def supabase_login_api(email: str, password: str) -> Dict[str, Any]:
    """Call Supabase GoTrue Auth REST API to authenticate credentials."""
    if not settings.SUPABASE_URL or not settings.SUPABASE_ANON_KEY:
        raise ValueError("Supabase configuration is not set")

    url = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/token?grant_type=password"
    headers = {
        "apikey": settings.SUPABASE_ANON_KEY,
        "Content-Type": "application/json",
    }
    body = {"email": email.lower().strip(), "password": password}

    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        resp = await client.post(url, json=body, headers=headers)
        if resp.status_code >= 400:
            error_data = resp.json()
            msg = (
                error_data.get("error_description")
                or error_data.get("msg")
                or error_data.get("message")
                or "Incorrect email or password"
            )
            raise RuntimeError(msg)
        return resp.json()


async def supabase_recover_api(email: str) -> Dict[str, Any]:
    """Call Supabase Auth password recovery API."""
    if not settings.SUPABASE_URL or not settings.SUPABASE_ANON_KEY:
        raise ValueError("Supabase configuration is not set")

    url = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/recover"
    headers = {
        "apikey": settings.SUPABASE_ANON_KEY,
        "Content-Type": "application/json",
    }
    redirect_url = f"{settings.FRONTEND_HOST.rstrip('/')}/reset-password"
    body = {"email": email.lower().strip()}

    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        resp = await client.post(url, json=body, headers=headers, params={"redirect_to": redirect_url})
        if resp.status_code >= 400:
            error_data = resp.json()
            msg = error_data.get("msg") or error_data.get("message") or resp.text
            raise RuntimeError(f"Recovery request failed: {msg}")
        return resp.json() if resp.text else {"message": "Recovery email sent"}


def supabase_admin_update_password(supabase_uid: str, password: str) -> None:
    """Update a Supabase GoTrue user's password via the Admin API after token verification."""
    service_key = settings.SUPABASE_SERVICE_ROLE_KEY
    if not settings.SUPABASE_URL or not service_key:
        raise ValueError("Supabase URL and service role key required for admin password reset")
    uid_obj = uuid.UUID(str(supabase_uid))
    url = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/admin/users/{uid_obj}"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=10.0, follow_redirects=False) as client:
        resp = client.put(url, json={"password": password}, headers=headers)
        if resp.status_code >= 400:
            error_data = resp.json() if resp.text else {}
            msg = error_data.get("msg") or error_data.get("message") or resp.text
            raise RuntimeError(f"Supabase password update failed: {msg}")
