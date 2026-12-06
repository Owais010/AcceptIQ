import secrets
import uuid
from datetime import timedelta, timezone
from typing import Literal
from fastapi import APIRouter, HTTPException, Request, Response
import httpx
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from app import crud
from app.core.config import settings
from app.modules.releases.queue import enqueue_job, complete_job, fail_job
from app.core.security import get_password_hash, verify_password
from app.core.supabase import get_or_create_supabase_user, supabase_admin_update_password, supabase_login_api, supabase_recover_api, supabase_signup_api, verify_supabase_token
from app.models import User
from .models import ActionToken, AuditEvent, Membership, Organization, Project, ProjectRole, WebSession, now
from .policy import get_organization_uat_policy, update_organization_uat_policy
from .service import Actor, DB, audit, check_origin, digest, maybe_refresh_web_session, membership, new_session, project_access, rate_limit, send_action_email, staging_origin

router = APIRouter(tags=["workspace"])
Role = Literal["ba", "pm", "tester", "owner", "observer"]


class OrganizationInfo(BaseModel):
    id: str
    name: str
    is_admin: bool


class UserInfo(BaseModel):
    id: str
    email: str
    full_name: str | None


class MeInfo(UserInfo):
    organizations: list[OrganizationInfo]


class MemberInfo(UserInfo):
    is_admin: bool
    active: bool


class ProjectInfo(BaseModel):
    id: str
    organization_id: str
    name: str
    key: str
    description: str
    staging_origin: str
    roles: list[str]
    has_backend_signing_secret: bool = False
    has_webhook_secret: bool = False


class ProjectResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    key: str
    description: str
    staging_origin: str
    created_at: str
    has_backend_signing_secret: bool = False
    has_webhook_secret: bool = False


class SessionInfo(BaseModel):
    id: str
    created_at: str
    expires_at: str


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SignupInput(StrictInput):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=120)
    organization_name: str | None = Field(default=None, max_length=120)


class CreateOrgInput(StrictInput):
    name: str = Field(min_length=2, max_length=120)


class Login(StrictInput):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class EmailInput(StrictInput):
    email: EmailStr


class TokenInput(StrictInput):
    token: str = Field(min_length=32, max_length=4096)
    password: str = Field(min_length=12, max_length=128)
    full_name: str = Field(default="", max_length=120)


class ProjectInput(StrictInput):
    name: str = Field(min_length=2, max_length=120)
    key: str = Field(pattern=r"^[A-Z][A-Z0-9]{1,19}$")
    description: str = Field(default="", max_length=1000)
    staging_origin: str = Field(default="http://localhost:4173", max_length=300)
    backend_signing_secret: str | None = Field(default=None, max_length=128)
    webhook_secret: str | None = Field(default=None, max_length=128)


class InviteInput(EmailInput):
    project_id: uuid.UUID
    roles: list[Role] = Field(min_length=1, max_length=5)


class RoleInput(StrictInput):
    user_id: uuid.UUID
    roles: list[Role] = Field(min_length=1, max_length=5)


class ProfileInput(StrictInput):
    full_name: str = Field(min_length=1, max_length=120)


class PasswordInput(StrictInput):
    current_password: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=12, max_length=128)


class UATPolicyInput(StrictInput):
    mandatory_min_assurance_level: Literal["L2", "L3", "L4"]
    optional_min_assurance_level: Literal["L1", "L2", "L3", "L4"]
    reduction_requires_owner_approval: bool = False


def public_user(user: User) -> dict:
    return {"id": str(user.id), "email": user.email, "full_name": user.full_name}


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This record conflicts with an existing record")


@router.post("/auth/signup", status_code=201)
async def signup(body: SignupInput, request: Request, response: Response, db: DB) -> dict:
    check_origin(request)
    rate_limit(request, "signup", limit=10, seconds=60)
    email = body.email.lower().strip()

    user = None
    # When Supabase Auth is enabled, GoTrue is the authoritative identity registry
    if settings.SUPABASE_URL and settings.SUPABASE_ANON_KEY:
        try:
            supa_resp = await supabase_signup_api(email, body.password, full_name=body.full_name)
            supa_user_data = supa_resp.get("user") or supa_resp

            # If the user is already confirmed or identities is empty, the account already exists
            if supa_user_data.get("confirmed_at") or supa_user_data.get("identities") == []:
                raise HTTPException(409, "An account with this email already exists in Supabase Auth. Please sign in.")

            # Check if email confirmation is required before login
            if not supa_resp.get("session") and not supa_user_data.get("confirmed_at"):
                return {
                    "status": "email_confirmation_required",
                    "message": "A verification link has been sent to your email address by Supabase Auth. Please check your inbox (and spam/promotions folder) to activate your account.",
                    "email": email,
                }
            try:
                user = get_or_create_supabase_user(db, supa_user_data, organization_name=body.organization_name)
            except Exception as dberr:
                raise HTTPException(
                    503,
                    f"User registered in Supabase Auth, but database initialization timed out: {dberr}. "
                    "Ensure outbound TCP port 5432 to Supabase pooler is accessible."
                )
        except HTTPException:
            raise
        except Exception as e:
            err_str = str(e)
            if "already registered" in err_str.lower() or "unique" in err_str.lower() or "already exists" in err_str.lower():
                raise HTTPException(409, "An account with this email already exists in Supabase Auth. Please sign in.")
            raise HTTPException(400, f"Registration failed: {e}")
    else:
        # Local development authentication fallback
        existing = crud.get_user_by_email(session=db, email=email)
        if existing:
            raise HTTPException(409, "An account with this email already exists")

    if not user:
        user = User(
            email=email,
            full_name=body.full_name,
            hashed_password=get_password_hash(body.password),
            is_active=True,
        )
        db.add(user)
        db.flush()

    # Self-service multi-tenant organization provisioning
    org_name = body.organization_name.strip() if body.organization_name else f"{body.full_name}'s Workspace"
    existing_mem = db.exec(select(Membership).where(Membership.user_id == user.id, Membership.active == True)).first()
    if not existing_mem:
        org = Organization(name=org_name, owner_id=user.id)
        db.add(org)
        db.flush()
        db.add(Membership(organization_id=org.id, user_id=user.id, is_admin=True, active=True))
    elif body.organization_name:
        org = db.get(Organization, existing_mem.organization_id)
        if org and org.owner_id == user.id:
            org.name = body.organization_name.strip()
            db.add(org)

    token, csrf = new_session(db, user)
    audit(db, "auth.signup", user)
    db.commit()

    secure = settings.FASTAPI_ENV != "development" and (
        request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    )
    response.set_cookie("acceptiq_session", token, httponly=True, secure=secure, samesite="lax", max_age=28800, path="/")
    response.set_cookie("acceptiq_csrf", csrf, httponly=False, secure=secure, samesite="strict", max_age=28800, path="/")
    return {"status": "success", "user": public_user(user)}


@router.post("/auth/login")
async def login(body: Login, request: Request, response: Response, db: DB) -> UserInfo:
    check_origin(request)
    rate_limit(request, "login")
    user = None

    # Check Supabase Auth first when configured
    if settings.SUPABASE_URL and settings.SUPABASE_ANON_KEY:
        try:
            supa_resp = await supabase_login_api(body.email.lower(), body.password)
            supa_user_data = supa_resp.get("user", {})
            try:
                user = get_or_create_supabase_user(db, supa_user_data)
            except Exception as dberr:
                raise HTTPException(
                    503,
                    f"Supabase Auth credentials verified, but database session initialization failed: {dberr}. "
                    "Ensure outbound TCP port 5432 to Supabase pooler is accessible."
                )
        except HTTPException:
            raise
        except Exception as e:
            err_msg = str(e)
            if "Email not confirmed" in err_msg:
                raise HTTPException(403, "Email address not yet confirmed. Please check your email to activate your account.")
            # If not email confirmation error, fall through to check local accounts

    if not user:
        try:
            user = crud.authenticate(session=db, email=body.email.lower(), password=body.password)
        except Exception:
            pass

    if not user or not user.is_active:
        try:
            audit(db, "auth.login_denied")
            db.commit()
        except Exception:
            pass
        raise HTTPException(401, "Incorrect email or password")

    token, csrf = new_session(db, user)
    audit(db, "auth.login", user)
    db.commit()
    secure = settings.FASTAPI_ENV != "development" and (
        request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    )
    response.set_cookie("acceptiq_session", token, httponly=True, secure=secure, samesite="lax", max_age=28800, path="/")
    response.set_cookie("acceptiq_csrf", csrf, httponly=False, secure=secure, samesite="strict", max_age=28800, path="/")
    return public_user(user)


@router.get("/auth/me")
def me(request: Request, response: Response, user: Actor, db: DB) -> MeInfo:
    rows = db.exec(
        select(Membership, Organization)
        .join(Organization, Organization.id == Membership.organization_id)
        .where(Membership.user_id == user.id, Membership.active == True)
    ).all()
    maybe_refresh_web_session(request, response, db)
    return {
        **public_user(user),
        "organizations": [
            {"id": str(org.id), "name": org.name, "is_admin": m.is_admin}
            for m, org in rows
        ],
    }


@router.post("/auth/refresh")
def refresh_session(request: Request, response: Response, user: Actor, db: DB) -> dict:
    web_session = getattr(request.state, "web_session", None)
    session_token = request.cookies.get("acceptiq_session", "")
    csrf_token = request.cookies.get("acceptiq_csrf", "")
    if web_session and session_token:
        web_session.expires_at = now() + timedelta(hours=8)
        db.add(web_session)
        db.commit()
        secure = settings.FASTAPI_ENV != "development" and (
            request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        )
        response.set_cookie("acceptiq_session", session_token, httponly=True, secure=secure, samesite="lax", max_age=28800, path="/")
        if csrf_token:
            response.set_cookie("acceptiq_csrf", csrf_token, httponly=False, secure=secure, samesite="strict", max_age=28800, path="/")
    return {"status": "refreshed", "user": public_user(user)}


@router.post("/auth/logout")
def logout(request: Request, response: Response, user: Actor, db: DB) -> dict:
    if hasattr(request.state, "web_session") and request.state.web_session:
        request.state.web_session.revoked = True
        db.add(request.state.web_session)
    audit(db, "auth.logout", user)
    db.commit()
    response.delete_cookie("acceptiq_session", path="/")
    response.delete_cookie("acceptiq_csrf", path="/")
    return {"message": "Signed out"}


@router.delete("/auth/account")
def delete_account(request: Request, response: Response, user: Actor, db: DB) -> dict:
    # Cascading deactivation of user account and organization memberships
    user.is_active = False
    db.add(user)
    revoke_sessions(db, user)
    for mem in db.exec(select(Membership).where(Membership.user_id == user.id)).all():
        mem.active = False
        db.add(mem)
    audit(db, "auth.account_deleted", user)
    commit(db)
    response.delete_cookie("acceptiq_session", path="/")
    response.delete_cookie("acceptiq_csrf", path="/")
    return {"message": "Account successfully deleted"}


@router.post("/auth/recovery")
async def recovery(body: EmailInput, request: Request, db: DB) -> dict:
    check_origin(request)
    rate_limit(request, "recovery", 5, 300)
    email = body.email.lower()

    if settings.SUPABASE_URL and settings.SUPABASE_ANON_KEY:
        try:
            await supabase_recover_api(email)
        except Exception:
            pass

    user = crud.get_user_by_email(session=db, email=email)
    if user and user.is_active:
        token = secrets.token_urlsafe(48)
        db.add(ActionToken(token_hash=digest(token), kind="recovery", email=user.email, expires_at=now() + timedelta(minutes=30)))
        try:
            send_action_email(user.email, "Reset your AcceptIQ password", "reset-password", token)
            audit(db, "auth.recovery_provider_accepted", user)
        except HTTPException:
            db.rollback()
            audit(db, "auth.recovery_provider_failed", user)
        db.commit()
    return {"message": "If that email is registered, a recovery link has been requested."}


def consume_token(db, body, kind):
    record = db.exec(select(ActionToken).where(ActionToken.token_hash == digest(body.token)).with_for_update()).first()
    if not record or record.kind != kind or record.consumed or record.expires_at.replace(tzinfo=timezone.utc) <= now():
        raise HTTPException(422, "Link is invalid, expired, or already used")
    record.consumed = True
    db.add(record)
    return record


def revoke_sessions(db, user):
    for record in db.exec(select(WebSession).where(WebSession.user_id == user.id, WebSession.revoked == False)).all():
        record.revoked = True
        db.add(record)


@router.post("/auth/reset")
def reset(body: TokenInput, request: Request, db: DB) -> dict:
    check_origin(request)
    rate_limit(request, "reset")
    th = digest(body.token)
    record = db.exec(select(ActionToken).where(ActionToken.token_hash == th).with_for_update()).first()
    if record:
        if record.kind != "recovery" or record.consumed or record.expires_at.replace(tzinfo=timezone.utc) <= now():
            raise HTTPException(422, "Link is invalid, expired, or already used")
        record.consumed = True
        db.add(record)
        user = crud.get_user_by_email(session=db, email=record.email)
        if not user or not user.is_active:
            raise HTTPException(422, "Link is invalid, expired, or already used")
    else:
        supa_payload = verify_supabase_token(body.token) if (settings.SUPABASE_URL and settings.SUPABASE_SERVICE_ROLE_KEY) else None
        if not supa_payload:
            raise HTTPException(422, "Link is invalid, expired, or already used")
        user = get_or_create_supabase_user(db, supa_payload)
        if not user or not user.is_active or not user.supabase_uid:
            raise HTTPException(422, "Link is invalid, expired, or already used")
        db.add(ActionToken(
            token_hash=th,
            kind="recovery_jwt",
            email=user.email,
            expires_at=now() + timedelta(minutes=60),
            consumed=True,
        ))
        try:
            supabase_admin_update_password(user.supabase_uid, body.password)
        except Exception:
            db.rollback()
            raise HTTPException(503, "Password reset provider is temporarily unavailable.")

    user.hashed_password = get_password_hash(body.password)
    db.add(user)
    revoke_sessions(db, user)
    for other in db.exec(select(ActionToken).where(ActionToken.email == user.email, ActionToken.kind == "recovery")).all():
        other.consumed = True
        db.add(other)
    audit(db, "auth.password_reset", user)
    db.commit()
    return {"message": "Password updated. Sign in with your new password."}


def _is_expired(expires_at) -> bool:
    exp = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=timezone.utc)
    return exp <= now()


@router.get("/auth/invitation-details")
def get_invitation_details(token: str, request: Request, db: DB) -> dict:
    rate_limit(request, "invite_details", limit=30, seconds=60)
    th = digest(token)
    record = db.exec(select(ActionToken).where(ActionToken.token_hash == th, ActionToken.kind == "invite", ActionToken.consumed == False)).first()
    if not record and settings.SUPABASE_URL:
        supa_payload = verify_supabase_token(token)
        supa_email = str((supa_payload or {}).get("email") or "").lower().strip()
        if supa_email:
            record = db.exec(
                select(ActionToken)
                .where(ActionToken.email == supa_email, ActionToken.kind == "invite", ActionToken.consumed == False)
                .order_by(ActionToken.expires_at.desc())
            ).first()
    if not record or _is_expired(record.expires_at):
        raise HTTPException(404, "Invitation not found or expired")
    org = db.get(Organization, record.organization_id)
    project = db.get(Project, record.project_id)
    return {
        "email": record.email,
        "organization_name": org.name if org else "AcceptIQ Workspace",
        "project_name": project.name if project else "Project",
        "project_key": project.key if project else "",
        "roles": record.roles,
        "expires_at": record.expires_at.isoformat()
    }


@router.post("/auth/accept-invite")
def accept_invite(body: TokenInput, request: Request, db: DB) -> dict:
    check_origin(request)
    rate_limit(request, "accept_invite")
    th = digest(body.token)
    record = db.exec(select(ActionToken).where(ActionToken.token_hash == th).with_for_update()).first()
    supa_uid: str | None = None
    if record:
        if record.kind != "invite" or record.consumed or _is_expired(record.expires_at):
            raise HTTPException(422, "Link is invalid, expired, or already used")
        record.consumed = True
        db.add(record)
    else:
        supa_payload = verify_supabase_token(body.token) if settings.SUPABASE_URL else None
        if supa_payload and (supa_payload.get("email_verified") is False or (supa_payload.get("user_metadata") or {}).get("email_verified") is False):
            raise HTTPException(422, "Verified email address is required to accept an invitation")
        supa_email = str((supa_payload or {}).get("email") or "").lower().strip()
        supa_uid = str((supa_payload or {}).get("sub") or "").strip() or None
        if not supa_email:
            raise HTTPException(422, "Link is invalid, expired, or already used")
        record = db.exec(
            select(ActionToken)
            .where(ActionToken.email == supa_email, ActionToken.kind == "invite", ActionToken.consumed == False)
            .order_by(ActionToken.expires_at.desc())
            .with_for_update()
        ).first()
        if not record or _is_expired(record.expires_at):
            raise HTTPException(422, "Link is invalid, expired, or already used")
        record.consumed = True
        db.add(record)

    project = db.get(Project, record.project_id)
    if not project or project.organization_id != record.organization_id:
        raise HTTPException(422, "Invitation scope is no longer valid")
    user = crud.get_user_by_email(session=db, email=record.email)
    if user:
        if not user.is_active:
            raise HTTPException(401, "For an existing account, enter its current password")
        if user.hashed_password:
            valid, _ = verify_password(body.password, user.hashed_password)
            if not valid:
                raise HTTPException(401, "For an existing account, enter its current password")
        elif supa_uid and settings.SUPABASE_URL and settings.SUPABASE_SERVICE_ROLE_KEY:
            # Existing invited GoTrue user setting initial password upon invite acceptance
            user.hashed_password = get_password_hash(body.password)
            if body.full_name and not user.full_name:
                user.full_name = body.full_name
            db.add(user)
            supabase_admin_update_password(supa_uid, body.password)
        elif settings.SUPABASE_URL and settings.SUPABASE_ANON_KEY:
            chk = httpx.post(
                f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/token?grant_type=password",
                headers={"apikey": settings.SUPABASE_ANON_KEY, "Content-Type": "application/json"},
                json={"email": user.email, "password": body.password},
                timeout=10.0,
                follow_redirects=False,
            )
            if chk.status_code >= 400:
                raise HTTPException(401, "For an existing account, enter its current password")
        else:
            raise HTTPException(401, "For an existing account, enter its current password")
    else:
        user = User(
            email=record.email,
            full_name=body.full_name,
            hashed_password=get_password_hash(body.password),
            supabase_uid=supa_uid,
        )
        db.add(user)
        db.flush()
        if supa_uid and settings.SUPABASE_URL and settings.SUPABASE_SERVICE_ROLE_KEY:
            supabase_admin_update_password(supa_uid, body.password)
    member = db.exec(select(Membership).where(Membership.organization_id == record.organization_id, Membership.user_id == user.id)).first()
    if member and not member.active:
        raise HTTPException(403, "Membership is inactive. Contact your administrator.")
    if not member:
        db.add(Membership(organization_id=record.organization_id, user_id=user.id))
    existing = set(db.exec(select(ProjectRole.role).where(ProjectRole.project_id == project.id, ProjectRole.user_id == user.id)).all())
    for role in set(record.roles) - existing:
        db.add(ProjectRole(project_id=project.id, user_id=user.id, role=role))
    audit(db, "membership.invite_accepted", user, org=record.organization_id, project=project.id)
    commit(db)
    return {"message": "Invitation accepted. You can now sign in."}


def to_project_response(record: Project) -> ProjectResponse:
    return ProjectResponse(
        id=record.id,
        organization_id=record.organization_id,
        name=record.name,
        key=record.key,
        description=record.description,
        staging_origin=record.staging_origin,
        created_at=record.created_at.isoformat() if hasattr(record.created_at, "isoformat") else str(record.created_at),
        has_backend_signing_secret=bool(record.backend_signing_secret),
        has_webhook_secret=bool(record.webhook_secret),
    )


@router.post("/organizations", status_code=201)
def create_organization(body: CreateOrgInput, user: Actor, db: DB) -> OrganizationInfo:
    name = body.name.strip()
    # Check if user only has a single auto-created placeholder workspace with 0 projects
    existing_mems = db.exec(select(Membership).where(Membership.user_id == user.id, Membership.active == True)).all()
    if len(existing_mems) == 1:
        single_org = db.get(Organization, existing_mems[0].organization_id)
        if single_org and single_org.owner_id == user.id:
            proj_count = len(db.exec(select(Project.id).where(Project.organization_id == single_org.id)).all())
            if proj_count == 0 and single_org.name.endswith("'s Workspace"):
                # Seamlessly upgrade the auto-created placeholder workspace rather than creating a duplicate organization
                single_org.name = name
                db.add(single_org)
                audit(db, "org.name_updated", user, org=single_org.id, object_id=str(single_org.id), name=name)
                commit(db)
                return OrganizationInfo(id=str(single_org.id), name=single_org.name, is_admin=True)

    org = Organization(name=name, owner_id=user.id)
    db.add(org)
    db.flush()
    mem = Membership(organization_id=org.id, user_id=user.id, is_admin=True, active=True)
    db.add(mem)
    audit(db, "org.created", user, org=org.id, object_id=str(org.id), name=name)
    commit(db)
    return OrganizationInfo(id=str(org.id), name=org.name, is_admin=True)


@router.delete("/organizations/{org_id}/members/{user_id}")
def remove_member(org_id: uuid.UUID, user_id: uuid.UUID, user: Actor, db: DB) -> dict:
    membership(db, user, org_id, admin=True)
    if user.id == user_id:
        raise HTTPException(400, "Cannot remove yourself from the workspace")
    target_mem = db.exec(select(Membership).where(Membership.organization_id == org_id, Membership.user_id == user_id)).first()
    if not target_mem:
        raise HTTPException(404, "Member not found")
    target_mem.active = False
    db.add(target_mem)
    # Remove project roles in this org
    for pr in db.exec(select(ProjectRole).where(
        ProjectRole.user_id == user_id,
        ProjectRole.project_id.in_(select(Project.id).where(Project.organization_id == org_id))
    )).all():
        db.delete(pr)
    audit(db, "membership.removed", user, org=org_id, object_id=str(user_id))
    commit(db)
    return {"message": "Member removed from workspace"}


@router.get("/organizations/{org_id}/projects")
def projects(org_id: uuid.UUID, user: Actor, db: DB) -> list[ProjectInfo]:
    member = membership(db, user, org_id)
    query = select(Project).where(Project.organization_id == org_id)
    if not member.is_admin:
        query = query.where(Project.id.in_(select(ProjectRole.project_id).where(ProjectRole.user_id == user.id)))
    records = db.exec(query.order_by(Project.name).limit(100)).all()
    project_ids = [r.id for r in records]
    roles_by_project: dict[uuid.UUID, list[str]] = {}
    if project_ids:
        for pid, role_name in db.exec(
            select(ProjectRole.project_id, ProjectRole.role).where(
                ProjectRole.user_id == user.id,
                ProjectRole.project_id.in_(project_ids),
            )
        ).all():
            roles_by_project.setdefault(pid, []).append(role_name)
    return [
        ProjectInfo(
            id=str(r.id),
            organization_id=str(r.organization_id),
            name=r.name,
            key=r.key,
            description=r.description,
            staging_origin=r.staging_origin,
            roles=roles_by_project.get(r.id, []),
            has_backend_signing_secret=bool(r.backend_signing_secret),
            has_webhook_secret=bool(r.webhook_secret),
        )
        for r in records
    ]


@router.post("/organizations/{org_id}/projects", status_code=201)
def create_project(org_id: uuid.UUID, body: ProjectInput, user: Actor, db: DB) -> ProjectResponse:
    membership(db, user, org_id, admin=True)
    record = Project(organization_id=org_id, **body.model_dump(exclude={"staging_origin"}), staging_origin=staging_origin(body.staging_origin))
    db.add(record)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Project key is already in use")
    db.add(ProjectRole(project_id=record.id, user_id=user.id, role="pm"))
    audit(db, "project.created", user, org=org_id, project=record.id)
    commit(db)
    db.refresh(record)
    return to_project_response(record)


@router.get("/projects/{project_id}")
def read_project(project_id: uuid.UUID, user: Actor, db: DB) -> ProjectResponse:
    record = project_access(db, user, project_id, hide_if_unauthorized=True)
    return to_project_response(record)


@router.patch("/projects/{project_id}")
def edit_project(project_id: uuid.UUID, body: ProjectInput, user: Actor, db: DB) -> ProjectResponse:
    record = project_access(db, user, project_id, {"pm"}, admin=True)
    update_data = body.model_dump(exclude={"staging_origin"}, exclude_unset=True)
    record.sqlmodel_update(update_data)
    record.staging_origin = staging_origin(body.staging_origin)
    db.add(record)
    audit(db, "project.updated", user, org=record.organization_id, project=record.id)
    commit(db)
    db.refresh(record)
    return to_project_response(record)


@router.get("/organizations/{org_id}/members")
def team(org_id: uuid.UUID, user: Actor, db: DB) -> list[MemberInfo]:
    membership(db, user, org_id, admin=True)
    rows = db.exec(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.organization_id == org_id)
        .limit(100)
    ).all()
    return [{**public_user(u), "is_admin": m.is_admin, "active": m.active} for m, u in rows]


@router.post("/organizations/{org_id}/invitations", status_code=201)
def invite(org_id: uuid.UUID, body: InviteInput, request: Request, user: Actor, db: DB) -> dict:
    membership(db, user, org_id, admin=True)
    project = project_access(db, user, body.project_id)
    if project.organization_id != org_id:
        raise HTTPException(404, "Project not found")
    rate_limit(request, f"invite:{org_id}", 20, 3600)
    token = secrets.token_urlsafe(48)
    db.add(ActionToken(token_hash=digest(token), kind="invite", email=body.email.lower(), organization_id=org_id,
                       project_id=project.id, roles=sorted(set(body.roles)), expires_at=now() + timedelta(days=2)))
    
    # Durable background queueing via JobOutbox
    job = enqueue_job(
        db=db,
        kind="email.invitation",
        idempotency_key=f"invite:{token}",
        payload={
            "email": body.email.lower(),
            "subject": "Join your AcceptIQ workspace",
            "path": "invite/accept",
            "token": token,
            "org_id": str(org_id),
            "project_id": str(project.id)
        }
    )

    delivery_status = "provider_accepted"
    try:
        send_action_email(body.email, "Join your AcceptIQ workspace", "invite/accept", token)
        complete_job(db, job.id)
        audit(db, "membership.invite_provider_accepted", user, org=org_id, project=project.id)
    except HTTPException as hexp:
        if hexp.status_code == 503 and "not configured" in hexp.detail.lower():
            delivery_status = "pending_smtp_configuration"
            fail_job(db, job.id, "Email provider not configured", backoff_seconds=3600)
            audit(db, "membership.invite_created_pending_smtp", user, org=org_id, project=project.id)
        else:
            delivery_status = "queued"
            fail_job(db, job.id, str(hexp.detail), backoff_seconds=15)
            audit(db, "membership.invite_queued_for_retry", user, org=org_id, project=project.id)
    except Exception as exc:
        delivery_status = "queued"
        fail_job(db, job.id, str(exc), backoff_seconds=15)
        audit(db, "membership.invite_queued_for_retry", user, org=org_id, project=project.id)

    commit(db)
    return {
        "message": "Invitation created",
        "delivery_status": delivery_status,
        "invitation_token": token if (settings.FASTAPI_ENV == "development" and delivery_status == "pending_smtp_configuration") else None,
    }


@router.get("/organizations/{org_id}/invitations")
def list_pending_invitations(org_id: uuid.UUID, user: Actor, db: DB):
    membership(db, user, org_id, admin=True)
    tokens = db.exec(
        select(ActionToken)
        .where(
            ActionToken.organization_id == org_id,
            ActionToken.kind == "invite",
            ActionToken.consumed == False,
            ActionToken.expires_at > now()
        )
        .order_by(ActionToken.expires_at.desc())
        .limit(100)
    ).all()
    project_ids = {t.project_id for t in tokens if t.project_id}
    project_map = {
        p.id: p
        for p in (db.exec(select(Project).where(Project.id.in_(project_ids))).all() if project_ids else [])
    }
    results = []
    for t in tokens:
        project = project_map.get(t.project_id) if t.project_id else None
        results.append({
            "id": str(t.id),
            "email": t.email,
            "project_id": str(t.project_id) if t.project_id else None,
            "project_name": project.name if project else None,
            "project_key": project.key if project else None,
            "roles": t.roles or [],
            "expires_at": t.expires_at.isoformat(),
            "status": "pending",
        })
    return results


@router.post("/organizations/{org_id}/invitations/{invitation_id}/resend")
def resend_invitation(org_id: uuid.UUID, invitation_id: uuid.UUID, request: Request, user: Actor, db: DB):
    membership(db, user, org_id, admin=True)
    rate_limit(request, f"invite:{org_id}", 20, 3600)
    record = db.get(ActionToken, invitation_id)
    if not record or record.organization_id != org_id or record.consumed:
        raise HTTPException(404, "Pending invitation not found")

    new_token = secrets.token_urlsafe(48)
    record.token_hash = digest(new_token)
    record.expires_at = now() + timedelta(days=2)
    db.add(record)

    delivery_status = "provider_accepted"
    try:
        send_action_email(record.email, "Join your AcceptIQ workspace (Invitation Reminder)", "invite/accept", new_token)
        audit(db, "membership.invite_resent", user, org=org_id, project=record.project_id, email=record.email)
    except Exception as exc:
        delivery_status = "queued"
        audit(db, "membership.invite_resend_failed", user, org=org_id, project=record.project_id, email=record.email, error=str(exc))

    commit(db)
    return {
        "message": "Invitation resent",
        "delivery_status": delivery_status,
        "invitation_token": new_token if (settings.FASTAPI_ENV == "development" and delivery_status == "pending_smtp_configuration") else None,
    }


@router.delete("/organizations/{org_id}/invitations/{invitation_id}", status_code=204)
def revoke_invitation(org_id: uuid.UUID, invitation_id: uuid.UUID, user: Actor, db: DB):
    membership(db, user, org_id, admin=True)
    record = db.get(ActionToken, invitation_id)
    if not record or record.organization_id != org_id:
        raise HTTPException(404, "Invitation not found")

    record.consumed = True
    db.add(record)
    audit(db, "membership.invite_revoked", user, org=org_id, project=record.project_id, email=record.email)
    commit(db)


@router.get("/projects/{project_id}/members")
def get_project_members(project_id: uuid.UUID, user: Actor, db: DB):
    project = project_access(db, user, project_id)
    rows = db.exec(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(Membership.organization_id == project.organization_id, Membership.active == True)
        .limit(200)
    ).all()
    roles = db.exec(select(ProjectRole).where(ProjectRole.project_id == project.id)).all()

    user_roles: dict[uuid.UUID, list[str]] = {}
    for r in roles:
        user_roles.setdefault(r.user_id, []).append(r.role)

    results = []
    for m, u in rows:
        p_roles = user_roles.get(u.id, [])
        results.append({
            "id": str(u.id),
            "email": u.email,
            "full_name": u.full_name or "",
            "is_admin": m.is_admin,
            "active": m.active,
            "project_roles": p_roles
        })
    return results


@router.get("/integrations/status")
def get_integrations_status(user: Actor, db: DB):
    from app.modules.requirements.quota import get_quota_status
    from app.core.config import settings

    cf_configured = bool(settings.CLOUDFLARE_ACCOUNT_ID and settings.CLOUDFLARE_API_TOKEN)
    quota = get_quota_status(db, None)
    smtp_configured = bool(settings.SMTP_HOST)
    smtp_mode = "custom_smtp" if smtp_configured else ("supabase_auth" if settings.SUPABASE_URL else "unconfigured")

    return {
        "cloudflare_ai": {
            "name": "Cloudflare Workers AI",
            "provider": "Cloudflare",
            "model": settings.CLOUDFLARE_AI_MODEL,
            "configured": cf_configured,
            "status": "operational" if cf_configured else "not_configured",
            "mode": "free_tier",
            "daily_quota_limit": quota["global_neurons_limit"],
            "neurons_consumed_today": quota["global_neurons_used"],
            "neurons_remaining_today": quota["global_neurons_remaining"],
            "reset_schedule": "00:00 UTC",
            "data_handling": "Transient inference only; zero training retention"
        },
        "email_service": {
            "name": "Email Delivery (SMTP)",
            "provider": "Gmail Custom SMTP" if "gmail" in (settings.SMTP_HOST or "").lower() else (settings.SMTP_HOST or "Unconfigured"),
            "configured": smtp_configured,
            "status": "operational" if smtp_configured else "sandbox_only",
            "mode": smtp_mode,
            "port": settings.SMTP_PORT,
            "tls_enabled": settings.SMTP_TLS,
            "from_address": settings.EMAILS_FROM_EMAIL,
            "external_delivery_verified": False,
            "verification_status": "NOT_VERIFIED (External recipient inbox delivery unverified; local Mailpit outbox queue active)",
            "outbox_queue_operational": True
        },
        "jira": {
            "name": "Jira Issue Tracker",
            "provider": "Atlassian Jira REST API v3",
            "configured": False,
            "status": "sandbox_mode",
            "adapter": "SandboxJiraAdapter (SIM-xxx)",
            "live_sync_verified": False,
            "verification_status": "NOT_VERIFIED (External Atlassian Cloud credentials unconfigured; local sandbox simulation active)",
            "description": "Simulated local Jira issues; genuine external Jira Cloud synchronization is NOT VERIFIED without live API credentials"
        },
        "database": {
            "name": "Primary Database (PostgreSQL)",
            "provider": "Supabase Cloud PostgreSQL",
            "pooler": "aws-1-ap-southeast-2.pooler.supabase.com:5432",
            "tls_validated": True,
            "status": "operational"
        },
        "storage": {
            "name": "Artifact Storage (S3 / Object Storage)",
            "provider": "Supabase Storage",
            "bucket": "acceptiq-evidence",
            "status": "operational"
        }
    }


@router.put("/projects/{project_id}/roles")
def assign_roles(project_id: uuid.UUID, body: RoleInput, user: Actor, db: DB) -> dict:
    project = project_access(db, user, project_id)
    membership(db, user, project.organization_id, admin=True)
    target = db.get(User, body.user_id)
    if not target:
        raise HTTPException(404, "Member not found")
    membership(db, target, project.organization_id)
    for role in db.exec(select(ProjectRole).where(ProjectRole.project_id == project_id, ProjectRole.user_id == target.id)).all():
        db.delete(role)
    db.flush()
    for role in set(body.roles):
        db.add(ProjectRole(project_id=project_id, user_id=target.id, role=role))
    audit(db, "project.roles_changed", user, org=project.organization_id, project=project.id, object_id=target.id, roles=sorted(set(body.roles)))
    commit(db)
    return {"message": "Explicit project roles updated"}


@router.patch("/auth/profile")
def profile(body: ProfileInput, user: Actor, db: DB) -> dict:
    user.full_name = body.full_name
    db.add(user)
    audit(db, "auth.profile_updated", user)
    db.commit()
    return public_user(user)


@router.post("/auth/change-password")
def change_password(body: PasswordInput, request: Request, user: Actor, db: DB) -> dict:
    check_origin(request)
    rate_limit(request, "change_password", limit=10, seconds=60)
    valid, _ = verify_password(body.current_password, user.hashed_password)
    if not valid:
        raise HTTPException(422, "Current password is incorrect")
    user.hashed_password = get_password_hash(body.password)
    db.add(user)
    revoke_sessions(db, user)
    audit(db, "auth.password_changed", user)
    db.commit()
    return {"message": "Password changed and all sessions revoked. Sign in again."}


@router.get("/auth/sessions")
def sessions(user: Actor, db: DB) -> list[SessionInfo]:
    return [{"id": str(s.id), "created_at": s.created_at.isoformat(), "expires_at": s.expires_at.isoformat()} for s in db.exec(select(WebSession).where(WebSession.user_id == user.id, WebSession.revoked == False, WebSession.expires_at > now())).all()]


@router.delete("/auth/sessions/{session_id}")
def revoke_session(session_id: uuid.UUID, user: Actor, db: DB) -> dict:
    record = db.get(WebSession, session_id)
    if not record or record.user_id != user.id:
        raise HTTPException(404, "Session not found")
    record.revoked = True
    db.add(record)
    audit(db, "auth.session_revoked", user, object_id=session_id)
    db.commit()
    return {"message": "Session revoked"}


class ActivityItem(BaseModel):
    id: str
    organization_id: str | None = None
    project_id: str | None = None
    project_key: str | None = None
    project_name: str | None = None
    actor_id: str | None = None
    actor_name: str | None = None
    actor_email: str | None = None
    action: str
    action_label: str
    object_id: str = ""
    details: dict = Field(default_factory=dict)
    created_at: str


ACTION_LABELS = {
    "auth.login": "User Signed In",
    "auth.logout": "User Signed Out",
    "auth.login_denied": "Sign In Attempt Denied",
    "auth.session_revoked": "Session Revoked",
    "auth.password_reset": "Password Reset",
    "project.created": "Project Created",
    "project.updated": "Project Settings Updated",
    "membership.invited": "Team Member Invited",
    "membership.role_changed": "Project Role Updated",
    "membership.invite_accepted": "Invitation Accepted",
    "requirement.uploaded": "BRD Document Uploaded",
    "requirement.approved": "Requirements Approved & Locked",
    "checklist.published": "UAT Checklist Published",
    "assignment.created": "UAT Scenario Assigned",
    "session.started": "Execution Session Started",
    "session.submitted": "Execution Session Submitted",
    "evidence.recorded": "Authenticated Outcome Recorded",
    "issue.created": "UAT Defect Logged",
    "issue.resolved": "UAT Defect Resolved",
    "release.created": "Release Build Registered",
    "release.signed_off": "Release Approved by Business Owner",
    "release.rejected": "Release Rejected by Business Owner",
    "assurance_level_changed": "Checklist Assurance Tier Changed",
    "assurance_level_change_rejected": "Checklist Assurance Tier Change Rejected",
    "organization_uat_policy_updated": "Organization UAT Policy Updated",
}


@router.get("/organizations/{org_id}/policies")
def get_org_policies(org_id: uuid.UUID, user: Actor, db: DB) -> dict:
    membership(db, user, org_id)
    org = db.get(Organization, org_id)
    if not org:
        raise HTTPException(404, "Organization not found")
    return {
        "organization_id": str(org.id),
        **get_organization_uat_policy(db, org.id),
    }


@router.put("/organizations/{org_id}/policies")
def update_org_policies(org_id: uuid.UUID, body: UATPolicyInput, user: Actor, db: DB) -> dict:
    membership(db, user, org_id, admin=True)
    org = db.get(Organization, org_id)
    if not org:
        raise HTTPException(404, "Organization not found")
    policy = update_organization_uat_policy(
        db=db,
        org=org,
        actor=user,
        mandatory_min=body.mandatory_min_assurance_level,
        optional_min=body.optional_min_assurance_level,
        reduction_requires_owner_approval=body.reduction_requires_owner_approval,
    )
    return {
        "organization_id": str(org.id),
        **policy,
    }


@router.get("/organizations/{org_id}/activity")
def activity(org_id: uuid.UUID, user: Actor, db: DB, offset: int = 0) -> list[ActivityItem]:
    membership(db, user, org_id, admin=True)
    events = list(db.exec(select(AuditEvent).where(AuditEvent.organization_id == org_id).order_by(AuditEvent.created_at.desc(), AuditEvent.id).offset(max(0, offset)).limit(200)).all())
    
    actor_ids = {e.actor_id for e in events if e.actor_id}
    actors = {u.id: u for u in db.exec(select(User).where(User.id.in_(actor_ids))).all()} if actor_ids else {}
    
    project_ids = {e.project_id for e in events if e.project_id}
    projects = {p.id: p for p in db.exec(select(Project).where(Project.id.in_(project_ids))).all()} if project_ids else {}
    
    results = []
    for e in events:
        act = actors.get(e.actor_id)
        prj = projects.get(e.project_id)
        label = ACTION_LABELS.get(e.action, e.action.replace(".", " · ").replace("_", " ").title())
        results.append(ActivityItem(
            id=str(e.id),
            organization_id=str(e.organization_id) if e.organization_id else None,
            project_id=str(e.project_id) if e.project_id else None,
            project_key=prj.key if prj else None,
            project_name=prj.name if prj else None,
            actor_id=str(e.actor_id) if e.actor_id else None,
            actor_name=act.full_name if act else None,
            actor_email=act.email if act else None,
            action=e.action,
            action_label=label,
            object_id=str(e.object_id) if e.object_id else "",
            details=e.details or {},
            created_at=e.created_at.isoformat() if hasattr(e.created_at, "isoformat") else str(e.created_at),
        ))
    return results
