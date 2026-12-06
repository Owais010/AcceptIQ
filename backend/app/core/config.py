import os
import tempfile
from pathlib import Path
import warnings
from typing import Any, Literal, Self

from pydantic import (
    EmailStr,
    Field,
    HttpUrl,
    PostgresDsn,
    computed_field,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_DIR = Path(__file__).resolve().parents[3]
_ENV_PROD = str(_ROOT_DIR / ".env.production")
_ENV_DEFAULT = str(_ROOT_DIR / ".env")
_ENV_FILE = _ENV_PROD if os.getenv("FASTAPI_ENV") == "production" or os.getenv("ENVIRONMENT") == "production" or os.getenv("ENV_FILE") == ".env.production" else _ENV_DEFAULT


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Respect production environment file when running in production
        env_file=(_ENV_FILE, ".env", "../.env") if _ENV_FILE == _ENV_DEFAULT else (_ENV_FILE,),
        env_ignore_empty=True,
        extra="ignore",
    )
    API_V1_STR: str = "/api/v1"
    SECRET_KEY: str
    # 60 minutes * 24 hours * 8 days = 8 days
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 8
    FRONTEND_HOST: str = "http://localhost:5173"
    ADDITIONAL_ALLOWED_ORIGINS: str = ""
    FASTAPI_ENV: Literal["development", "staging", "production"] | None = None
    TEST_RATE_LIMIT_LOGIN: int | None = None

    PROJECT_NAME: str
    SENTRY_DSN: HttpUrl | None = None
    IS_SERVERLESS: bool = Field(
        default_factory=lambda: bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
    )
    CRON_SECRET: str | None = None
    DB_HEALTH_MONITOR_SECRET: str | None = None
    DATABASE_URL: PostgresDsn | str
    MIGRATION_DATABASE_URL: PostgresDsn | str | None = None
    RUNTIME_DATABASE_URL: PostgresDsn | str | None = None
    STORAGE_ROOT: str | None = None

    SUPABASE_URL: str | None = None
    SUPABASE_ANON_KEY: str | None = None
    SUPABASE_PUBLISHABLE_KEY: str | None = None
    SUPABASE_SERVICE_ROLE_KEY: str | None = None
    SUPABASE_SECRET_KEY: str | None = None
    SUPABASE_JWT_SECRET: str | None = None
    SUPABASE_DB_PASSWORD: str | None = None
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 5
    DATABASE_POOL_TIMEOUT: int = 30
    DATABASE_POOL_RECYCLE: int = 1800
    DATABASE_SSL_REQUIRE: bool = False

    # Zero-Cost Production AI Configuration
    CLOUDFLARE_ACCOUNT_ID: str | None = None
    CLOUDFLARE_API_TOKEN: str | None = None
    # @cf/google/gemma-4-26b-a4b-it confirmed active in Cloudflare catalog and working live (2026-12-02).
    CLOUDFLARE_AI_MODEL: str = "@cf/google/gemma-4-26b-a4b-it"
    # Larger active fallback confirmed in Cloudflare catalog (2026-12-02).
    CLOUDFLARE_ALTERNATIVE_MODEL: str = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
    LLAMACPP_BASE_URL: str | None = None
    LLAMACPP_API_KEY: str | None = None
    LLAMACPP_MODEL: str = "qwen3-4b"
    AI_GLOBAL_DAILY_NEURONS_LIMIT: int = 10000
    AI_ORG_DAILY_REQUESTS_LIMIT: int = 50
    AI_ORG_DAILY_NEURONS_LIMIT: int = 2500

    @computed_field
    @property
    def storage_path(self) -> Path:
        if self.STORAGE_ROOT:
            p = Path(self.STORAGE_ROOT)
        elif self.IS_SERVERLESS:
            p = Path(tempfile.gettempdir()) / "acceptiq-storage"
        else:
            p = Path(__file__).resolve().parents[3] / ".local" / "storage"
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            p = Path(tempfile.gettempdir()) / "acceptiq-storage"
            p.mkdir(parents=True, exist_ok=True)
        return p

    def get_evidence_storage_dir(self) -> Path:
        d = self.storage_path / "evidence"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def get_documents_storage_dir(self) -> Path:
        d = self.storage_path / "documents"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def get_reports_storage_dir(self) -> Path:
        d = self.storage_path / "reports"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @model_validator(mode="before")
    @classmethod
    def _inject_supabase_db_password(cls, data: Any) -> Any:
        if isinstance(data, dict):
            if (os.getenv("VERCEL") or os.getenv("VERCEL_ENV")) and not data.get("FRONTEND_HOST"):
                if os.getenv("VERCEL_ENV") == "production":
                    vercel_host = (
                        os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
                        or os.getenv("VERCEL_URL")
                        or os.getenv("VERCEL_BRANCH_URL")
                    )
                else:
                    vercel_host = (
                        os.getenv("VERCEL_BRANCH_URL")
                        or os.getenv("VERCEL_URL")
                        or os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
                    )
                if vercel_host:
                    cleaned_host = vercel_host.removeprefix("https://").removeprefix("http://").strip("/")
                    data["FRONTEND_HOST"] = f"https://{cleaned_host}"
            if not data.get("DATABASE_URL") and data.get("RUNTIME_DATABASE_URL"):
                data["DATABASE_URL"] = data["RUNTIME_DATABASE_URL"]
            db_pwd = data.get("SUPABASE_DB_PASSWORD")
            if db_pwd:
                for key in ("DATABASE_URL", "RUNTIME_DATABASE_URL", "MIGRATION_DATABASE_URL"):
                    val = data.get(key)
                    if val and any(ph in str(val) for ph in ("YOUR_DATABASE_PASSWORD", "<DB_PASSWORD>", "[YOUR-PASSWORD]")):
                        new_val = str(val)
                        for ph in ("YOUR_DATABASE_PASSWORD", "<DB_PASSWORD>", "[YOUR-PASSWORD]"):
                            new_val = new_val.replace(ph, db_pwd)
                        data[key] = new_val
                    elif not val and data.get("SUPABASE_URL"):
                        import urllib.parse
                        parsed_supa = urllib.parse.urlsplit(data.get("SUPABASE_URL", ""))
                        ref = parsed_supa.hostname.split(".")[0] if parsed_supa.hostname else ""
                        if ref:
                            data[key] = f"postgresql+psycopg://postgres.{ref}:{db_pwd}@aws-1-ap-southeast-2.pooler.supabase.com:5432/postgres?sslmode=require"
        return data

    @field_validator("DATABASE_URL", "MIGRATION_DATABASE_URL", "RUNTIME_DATABASE_URL", mode="before")
    @classmethod
    def _use_psycopg_driver(cls, value: str | PostgresDsn | None) -> str | None:
        if value is None:
            return None
        database_url = str(value)
        if database_url.startswith("sqlite"):
            return database_url
        for scheme in ("postgres://", "postgresql://"):
            if database_url.startswith(scheme):
                return database_url.replace(scheme, "postgresql+psycopg://", 1)
        return database_url

    SMTP_TLS: bool = True
    ALLOW_EXTERNAL_EMAIL: bool = False
    SMTP_SSL: bool = False
    SMTP_PORT: int = 587
    SMTP_HOST: str | None = None
    SMTP_USER: str | None = None
    SMTP_PASSWORD: str | None = None
    EMAILS_FROM_EMAIL: EmailStr | None = None
    EMAILS_FROM_NAME: str | None = None
    SUPABASE_SSL_CERT_PATH: str | None = None

    def get_ssl_ca_path(self) -> Path | None:
        if self.SUPABASE_SSL_CERT_PATH:
            p = Path(self.SUPABASE_SSL_CERT_PATH)
            if p.is_file():
                return p
        candidates = [
            Path.cwd() / "certs" / "prod-ca-2021.crt",
            Path(__file__).resolve().parents[2] / "certs" / "prod-ca-2021.crt",
            Path(__file__).resolve().parents[3] / "certs" / "prod-ca-2021.crt",
            Path(__file__).resolve().parents[3] / "prod-ca-2021.crt",
        ]
        for c in candidates:
            if c.is_file():
                return c
        return None

    @model_validator(mode="after")
    def _set_default_emails_from(self) -> Self:
        if not self.EMAILS_FROM_NAME:
            self.EMAILS_FROM_NAME = self.PROJECT_NAME
        return self

    EMAIL_RESET_TOKEN_EXPIRE_HOURS: int = 48

    @computed_field  # type: ignore[prop-decorator]
    @property
    def emails_enabled(self) -> bool:
        return bool(self.SMTP_HOST and self.EMAILS_FROM_EMAIL)

    EMAIL_TEST_USER: EmailStr = "test@example.com"
    FIRST_SUPERUSER: EmailStr | None = None
    FIRST_SUPERUSER_PASSWORD: str | None = None

    def _check_default_secret(self, var_name: str, value: str | None) -> None:
        if value == "changethis":
            message = (
                f'The value of {var_name} is "changethis", '
                "for security, please change it, at least for deployments."
            )
            if self.FASTAPI_ENV == "development":
                warnings.warn(message, stacklevel=1)
            else:
                raise ValueError(message)

    @model_validator(mode="after")
    def _enforce_non_default_secrets(self) -> Self:
        if self.FASTAPI_ENV != "development":
            if self.TEST_RATE_LIMIT_LOGIN is not None:
                raise ValueError("TEST_RATE_LIMIT_LOGIN override is strictly forbidden in non-development environments.")
            if len(self.SECRET_KEY) < 32 or not (self.FRONTEND_HOST.startswith("https://") or "127.0.0.1" in self.FRONTEND_HOST or "localhost" in self.FRONTEND_HOST):
                raise ValueError("Production requires a strong secret and valid origin (HTTPS or local test origin)")
        self._check_default_secret("SECRET_KEY", self.SECRET_KEY)
        if hasattr(self.DATABASE_URL, "hosts"):
            for host in self.DATABASE_URL.hosts():
                self._check_default_secret("DATABASE_URL password", host["password"])
        if self.FIRST_SUPERUSER_PASSWORD:
            self._check_default_secret(
                "FIRST_SUPERUSER_PASSWORD", self.FIRST_SUPERUSER_PASSWORD
            )

        if not self.SUPABASE_ANON_KEY and self.SUPABASE_PUBLISHABLE_KEY:
            self.SUPABASE_ANON_KEY = self.SUPABASE_PUBLISHABLE_KEY
        if not self.SUPABASE_SERVICE_ROLE_KEY and self.SUPABASE_SECRET_KEY:
            self.SUPABASE_SERVICE_ROLE_KEY = self.SUPABASE_SECRET_KEY

        return self


settings = Settings()  # type: ignore # ty: ignore[unused-ignore-comment]
