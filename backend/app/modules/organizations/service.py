import hashlib
import hmac
import httpx
import logging
import os
import secrets
import smtplib
import uuid
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Annotated
from urllib.parse import urlsplit
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, select
from app.core.config import settings
from app.core.db import engine
from app.core.supabase import get_or_create_supabase_user, verify_supabase_token
from app.models import User
from .models import AuditEvent, Membership, Organization, Project, ProjectRole, RateBucket, WebSession, now

logger = logging.getLogger(__name__)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def db_session():
    with Session(engine) as session:
        yield session


DB = Annotated[Session, Depends(db_session)]


def audit(db: Session, action: str, actor: User | None = None, org=None, project=None, object_id="", **details):
    if project and not org:
        proj_obj = db.get(Project, project)
        if proj_obj:
            org = proj_obj.organization_id
    if not org and actor:
        m = db.exec(select(Membership).where(Membership.user_id == actor.id)).first()
        if m:
            org = m.organization_id
    safe_details = {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in details.items()}
    db.add(AuditEvent(action=action, actor_id=actor.id if actor else None, organization_id=org,
                      project_id=project, object_id=str(object_id), details=safe_details))


def get_allowed_origins(include_dev_defaults: bool = False) -> list[str]:
    origins: list[str] = []

    def _add(raw: str) -> None:
        cleaned = raw.strip().rstrip("/")
        if cleaned and cleaned not in origins:
            origins.append(cleaned)

    if settings.FRONTEND_HOST:
        host = settings.FRONTEND_HOST.rstrip("/")
        _add(host)
        if "localhost" in host:
            _add(host.replace("localhost", "127.0.0.1"))
    for extra in (settings.ADDITIONAL_ALLOWED_ORIGINS or "").split(","):
        if extra.strip():
            _add(extra)
    for env_key in ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL", "VERCEL_URL"):
        v_host = os.getenv(env_key, "").strip()
        if v_host:
            _add(f"https://{v_host.removeprefix('https://').removeprefix('http://')}")
    if include_dev_defaults:
        for dev_origin in (
            "http://localhost:4173",
            "http://127.0.0.1:4173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
            "http://localhost:8001",
            "http://127.0.0.1:8001",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ):
            _add(dev_origin)
    return origins


def check_origin(request: Request):
    origin = request.headers.get("origin")
    if not origin:
        return
    allowed = set(get_allowed_origins(include_dev_defaults=False)) | {
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    }
    if origin.rstrip("/") not in allowed:
        raise HTTPException(403, f"Origin '{origin}' is not allowed")


_IN_MEMORY_RATE_BUCKETS: dict[str, tuple[int, float]] = {}
_DB_CONNECT_FAILED_UNTIL: float = 0.0


def rate_limit(request: Request, purpose: str, limit: int = 10, seconds: int = 60):
    global _DB_CONNECT_FAILED_UNTIL
    # Production rate limit behavior is strictly preserved by default (limit=10).
    # Isolated automated test suites can configure TEST_RATE_LIMIT_LOGIN via environment without weakening default security.
    # Strictly disallow override in non-development environments.
    if settings.FASTAPI_ENV == "development" and purpose == "login" and settings.TEST_RATE_LIMIT_LOGIN is not None:
        limit = settings.TEST_RATE_LIMIT_LOGIN
    stamp = now()
    now_ts = stamp.timestamp()
    key = digest(f"{purpose}:{request.client.host if request.client else 'unknown'}")
    count = 1

    used_db = False
    if now_ts >= _DB_CONNECT_FAILED_UNTIL:
        try:
            with Session(engine) as counter:
                query = insert(RateBucket).values(key=key, count=1, expires_at=stamp + timedelta(seconds=seconds))
                query = query.on_conflict_do_update(
                    index_elements=[RateBucket.key],
                    set_={
                        "count": case(
                            (RateBucket.expires_at < stamp, 1),
                            else_=RateBucket.count + 1,
                        ),
                        "expires_at": case(
                            (RateBucket.expires_at < stamp, stamp + timedelta(seconds=seconds)),
                            else_=RateBucket.expires_at,
                        ),
                    },
                ).returning(RateBucket.count)
                count = counter.execute(query).scalar_one()
                counter.commit()
            used_db = True
        except Exception as dberr:
            _DB_CONNECT_FAILED_UNTIL = now_ts + 300.0
            logger.warning(f"Database rate limit check failed ({dberr}); using resilient in-memory bucket.")

    if not used_db:
        curr, expiry = _IN_MEMORY_RATE_BUCKETS.get(key, (0, 0.0))
        if now_ts > expiry:
            curr = 1
            _IN_MEMORY_RATE_BUCKETS[key] = (1, now_ts + seconds)
        else:
            curr += 1
            _IN_MEMORY_RATE_BUCKETS[key] = (curr, expiry)
        count = curr

    if count > limit:
        raise HTTPException(429, "Too many requests. Please try again shortly.", headers={"Retry-After": str(seconds)})


def current_user(request: Request, db: DB) -> User:
    # 1. First check Authorization: Bearer <token> (Supabase Auth JWT or API token)
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        bearer_token = auth_header.split(" ", 1)[1].strip()
        supabase_payload = verify_supabase_token(bearer_token)
        if supabase_payload:
            user = get_or_create_supabase_user(db, supabase_payload)
            if user and user.is_active:
                return user

    # 2. Check browser session cookie (acceptiq_session)
    token = request.cookies.get("acceptiq_session", "")
    if not token:
        raise HTTPException(401, "Please sign in")
    row = db.exec(
        select(WebSession, User)
        .join(User, User.id == WebSession.user_id)
        .where(WebSession.token_hash == digest(token))
    ).first()
    if not row:
        raise HTTPException(401, "Please sign in")
    session, user = row
    if session.revoked:
        raise HTTPException(401, "Please sign in")
    session_exp = session.expires_at if session.expires_at.tzinfo is not None else session.expires_at.replace(tzinfo=UTC)
    if session_exp <= now():
        raise HTTPException(401, "Please sign in")
    if not user or not user.is_active:
        raise HTTPException(401, "Please sign in")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        check_origin(request)
        csrf = request.headers.get("x-csrf-token", "")
        if not csrf or not hmac.compare_digest(digest(csrf), session.csrf_hash):
            raise HTTPException(403, "CSRF verification failed")
    request.state.web_session = session
    return user


def maybe_refresh_web_session(request: Request, response: Response, db: Session) -> None:
    """Slide active WebSession expiration forward when past half its 8-hour TTL."""
    web_session = getattr(request.state, "web_session", None)
    session_token = request.cookies.get("acceptiq_session", "")
    csrf_token = request.cookies.get("acceptiq_csrf", "")
    if not web_session or not session_token:
        return
    exp = web_session.expires_at if web_session.expires_at.tzinfo is not None else web_session.expires_at.replace(tzinfo=UTC)
    current_time = now()
    if (exp - current_time) >= timedelta(hours=4):
        return
    web_session.expires_at = current_time + timedelta(hours=8)
    db.add(web_session)
    db.commit()
    secure = settings.FASTAPI_ENV != "development" and (
        request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    )
    response.set_cookie("acceptiq_session", session_token, httponly=True, secure=secure, samesite="lax", max_age=28800, path="/")
    if csrf_token:
        response.set_cookie("acceptiq_csrf", csrf_token, httponly=False, secure=secure, samesite="strict", max_age=28800, path="/")


Actor = Annotated[User, Depends(current_user)]


def membership(db: Session, user: User, organization_id: uuid.UUID, admin=False) -> Membership:
    member = db.exec(select(Membership).where(Membership.organization_id == organization_id,
                                             Membership.user_id == user.id, Membership.active)).first()
    if not member:
        raise HTTPException(404, "Workspace not found")
    if admin and not member.is_admin:
        raise HTTPException(403, "Organization administrator role required")
    return member


def project_access(db: Session, user: User, project_id: uuid.UUID, roles: set[str] | None = None, admin=False, hide_if_unauthorized: bool = False) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    member = db.exec(select(Membership).where(Membership.organization_id == project.organization_id,
                                             Membership.user_id == user.id, Membership.active)).first()
    if not member:
        if hide_if_unauthorized:
            raise HTTPException(404, "Project not found")
        raise HTTPException(403, "Not authorized to access this project")
    assigned = set(db.exec(select(ProjectRole.role).where(ProjectRole.project_id == project_id, ProjectRole.user_id == user.id)).all())
    if not assigned and not member.is_admin:
        if hide_if_unauthorized:
            raise HTTPException(404, "Project not found")
        raise HTTPException(403, "Not authorized to access this project")
    if roles and not assigned.intersection(roles) and not (admin and member.is_admin):
        raise HTTPException(403, "Required project role is missing")
    return project


def staging_origin(value: str) -> str:
    parsed = urlsplit(value)
    allowed_local = parsed.hostname in {"localhost", "127.0.0.1"}
    if parsed.scheme != "https" and not (allowed_local and parsed.scheme == "http"):
        raise HTTPException(422, "Staging origin must use HTTPS")
    if not parsed.hostname or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise HTTPException(422, "Enter an origin without path, credentials, query or fragment")
    return value.rstrip("/")


def send_action_email(email: str, subject: str, path: str, token: str) -> None:
    # 1. Authoritative Supabase Auth GoTrue invite API integration
    # When Supabase Auth is active and service role key is present, GoTrue dispatches
    # via the authoritative Custom SMTP (e.g. Gmail Custom SMTP) configured in Supabase.
    if settings.SUPABASE_URL and settings.SUPABASE_SERVICE_ROLE_KEY and "invite" in path:
        invite_url = f"{settings.FRONTEND_HOST.rstrip('/')}/{path}#token={token}"
        url = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/invite"
        headers = {
            "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
            "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
            "Content-Type": "application/json"
        }
        body = {
            "email": email.lower().strip(),
            "data": {
                "invite_token": token,
                "invite_path": path,
                "invite_url": invite_url
            }
        }
        try:
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(url, json=body, headers=headers, params={"redirect_to": invite_url})
                if resp.status_code < 400:
                    logger.info(f"Action email successfully dispatched via Supabase Auth GoTrue for {email}")
                    return
                else:
                    logger.warning(f"Supabase GoTrue invite returned HTTP {resp.status_code}: {resp.text}")
        except Exception as supa_err:
            logger.warning(f"Supabase GoTrue invite attempt encountered error: {supa_err}")

    # 2. Standard application SMTP fallback
    if not settings.SMTP_HOST:
        raise HTTPException(503, "Email provider is not configured")
    if settings.FASTAPI_ENV != "development" and not settings.ALLOW_EXTERNAL_EMAIL:
        raise HTTPException(503, "External email has not been authorized")
    message = EmailMessage()
    message["From"] = str(settings.EMAILS_FROM_EMAIL)
    message["To"] = email
    message["Subject"] = subject
    message.set_content(f"{subject}\n\n{settings.FRONTEND_HOST}/{path}#token={token}\n\nThis link expires and can be used only once. If unexpected, ignore this message.")
    try:
        cls = smtplib.SMTP_SSL if settings.SMTP_SSL else smtplib.SMTP
        with cls(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as smtp:
            if settings.SMTP_TLS and not settings.SMTP_SSL:
                smtp.starttls()
            if settings.SMTP_USER:
                smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD or "")
            if smtp.send_message(message):
                raise HTTPException(503, "Email provider rejected the recipient")
    except (OSError, smtplib.SMTPException):
        raise HTTPException(503, "Email provider unavailable")


def send_notification_email(email: str, subject: str, body_text: str) -> None:
    """Send plain notification email (e.g., deadline reminder) via configured SMTP."""
    if not settings.SMTP_HOST:
        raise HTTPException(503, "Email provider is not configured")
    if settings.FASTAPI_ENV != "development" and not settings.ALLOW_EXTERNAL_EMAIL:
        raise HTTPException(503, "External email has not been authorized")
    message = EmailMessage()
    message["From"] = str(settings.EMAILS_FROM_EMAIL)
    message["To"] = email
    message["Subject"] = subject
    message.set_content(body_text)
    try:
        cls = smtplib.SMTP_SSL if settings.SMTP_SSL else smtplib.SMTP
        with cls(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as smtp:
            if settings.SMTP_TLS and not settings.SMTP_SSL:
                smtp.starttls()
            if settings.SMTP_USER:
                smtp.login(settings.SMTP_USER, settings.SMTP_PASSWORD or "")
            if smtp.send_message(message):
                raise HTTPException(503, "Email provider rejected the recipient")
    except (OSError, smtplib.SMTPException):
        raise HTTPException(503, "Email provider unavailable")


def new_session(db: Session, user: User) -> tuple[str, str]:
    token, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    db.add(WebSession(user_id=user.id, token_hash=digest(token), csrf_hash=digest(csrf), expires_at=now() + timedelta(hours=8)))
    return token, csrf
