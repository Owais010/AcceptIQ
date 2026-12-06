import os
import re
import uuid
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlmodel import Session
from app.api.main import api_router
from app.core.config import settings
from app.core.db import engine

from app.modules.organizations.service import get_allowed_origins

app = FastAPI(
    title="AcceptIQ",
    version="0.1.0",
    docs_url="/api/v1/docs",
    redoc_url="/api/v1/redoc",
    openapi_url="/api/v1/openapi.json",
)

def _build_cors_origins() -> list[str]:
    return get_allowed_origins(include_dev_defaults=(settings.FASTAPI_ENV != "production"))

app.add_middleware(
    CORSMiddleware,
    allow_origins=_build_cors_origins(),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Accept", "Authorization", "Content-Type", "X-CSRF-Token", "X-Requested-With"],
)

_STAGING_INGEST_RE = re.compile(
    r"^/api/v1/sessions/([0-9a-fA-F-]{36})/(exchange-launch-token|consent|browser-events|rrweb-events|artifacts)$"
)

def _is_authorized_session_staging_origin(session_id_str: str, origin: str) -> bool:
    try:
        sid = uuid.UUID(session_id_str)
    except ValueError:
        return False
    parts = urlsplit(origin.strip())
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return False
    if parts.scheme != "https" and parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
        return False
    normalized = f"{parts.scheme}://{parts.netloc}".lower()
    from app.modules.evidence.models import ExecutionSession
    from app.modules.releases.models import ReleaseCycle
    from app.modules.organizations.models import Project
    with Session(engine) as db:
        sess = db.get(ExecutionSession, sid)
        if not sess:
            return False
        cycle = db.get(ReleaseCycle, sess.release_id)
        proj = db.get(Project, cycle.project_id) if cycle else None
        if not proj or not proj.staging_origin:
            return False
        proj_parts = urlsplit(proj.staging_origin.strip())
        proj_origin = f"{proj_parts.scheme}://{proj_parts.netloc}".lower()
        return normalized == proj_origin


@app.middleware("http")
async def security_headers(request: Request, call_next):
    request.state.request_id = str(uuid.uuid4())
    origin = request.headers.get("origin")
    matched_staging_origin: str | None = None
    m = _STAGING_INGEST_RE.match(request.url.path) if origin else None
    if m and origin:
        if _is_authorized_session_staging_origin(m.group(1), origin):
            matched_staging_origin = origin
            if request.method == "OPTIONS":
                response = Response(status_code=204)
                response.headers.update({
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": "POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type",
                    "Access-Control-Max-Age": "600",
                    "Vary": "Origin",
                })
                response.headers["X-Request-ID"] = request.state.request_id
                return response

    response = await call_next(request)
    if matched_staging_origin and "access-control-allow-origin" not in response.headers:
        response.headers["Access-Control-Allow-Origin"] = matched_staging_origin
        response.headers["Vary"] = "Origin"

    connect_sources = "'self'" if settings.FASTAPI_ENV == "production" else "'self' http://127.0.0.1:4173 http://localhost:4173 http://127.0.0.1:8000 http://127.0.0.1:8001"
    is_api_route = request.url.path.startswith("/api/")
    existing_cache_control = response.headers.get("Cache-Control", "")
    cache_control = (
        "no-store, no-cache, must-revalidate, max-age=0"
        if is_api_route or not existing_cache_control
        else existing_cache_control
    )
    response.headers.update({
        "X-Request-ID": request.state.request_id,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "DENY",
        "Cross-Origin-Opener-Policy": "same-origin",
        "X-Permitted-Cross-Domain-Policies": "none",
        "Cache-Control": cache_control,
        "Pragma": "no-cache",
        "CDN-Cache-Control": "no-store",
        "Vercel-CDN-Cache-Control": "no-store",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "Content-Security-Policy": (
            f"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            f"img-src 'self' data: blob:; font-src 'self' data:; connect-src {connect_sources}; "
            f"object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        ),
    })
    if settings.FASTAPI_ENV != "development":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return JSONResponse(status_code=exc.status_code, content={"code": f"HTTP_{exc.status_code}", "message": str(exc.detail),
        "request_id": getattr(request.state, "request_id", "")}, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return JSONResponse(status_code=422, content={"code": "VALIDATION_ERROR", "message": "Check the required fields and their formats.",
        "fields": [".".join(str(x) for x in err["loc"]) for err in exc.errors()], "request_id": request.state.request_id})


@app.exception_handler(Exception)
async def internal_error(request, exc):
    return JSONResponse(status_code=500, content={"code": "INTERNAL_ERROR", "message": "The request could not be completed.",
        "request_id": getattr(request.state, "request_id", "")})


@app.get("/api/v1/health/live", tags=["health"])
def live() -> dict:
    return {"status": "ok"}


@app.get("/api/v1/health/ready", tags=["health"])
def ready() -> dict:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(503, "Service unavailable")
    return {"status": "ready"}


app.include_router(api_router, prefix="/api/v1")
frontend = Path(__file__).parent / "frontend"
if (frontend / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/") or not (frontend / "index.html").is_file():
        raise HTTPException(404, "Page not found")
    if path == "favicon.svg" and (frontend / path).is_file():
        return FileResponse(frontend / path)
    return FileResponse(frontend / "index.html")
