"""Create development-only secrets without printing them or overwriting existing files."""
from pathlib import Path
import secrets

root = Path(__file__).resolve().parents[1]
local = root / ".local"
local.mkdir(exist_ok=True)
services = local / "services.env"
if not services.exists():
    services.write_text(f"POSTGRES_PASSWORD={secrets.token_urlsafe(32)}\n", encoding="utf-8")
password = services.read_text(encoding="utf-8").strip().split("=", 1)[1]
env = root / ".env"
if not env.exists():
    env.write_text(
        f"PROJECT_NAME=AcceptIQ\n"
        f"FASTAPI_ENV=development\n"
        f"SECRET_KEY={secrets.token_urlsafe(48)}\n"
        f"ACCEPTIQ_BACKEND_SECRET={secrets.token_urlsafe(32)}\n"
        f"FIRST_SUPERUSER=admin@acceptiq.example\n"
        f"FIRST_SUPERUSER_PASSWORD={secrets.token_urlsafe(24)}\n"
        f"DATABASE_URL=postgresql://acceptiq:{password}@127.0.0.1:55432/acceptiq\n"
        f"FRONTEND_HOST=http://localhost:5173\n"
        f"SMTP_HOST=127.0.0.1\nSMTP_PORT=1025\nSMTP_TLS=false\n"
        f"ALLOW_EXTERNAL_EMAIL=false\n"
        f"EMAILS_FROM_EMAIL=noreply@acceptiq.example\n",
        encoding="utf-8",
    )
print("Development configuration created in ignored .env and .local/services.env; secrets not displayed.")
