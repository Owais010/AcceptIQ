"""Fail-closed database ownership checks for destructive AcceptIQ tests."""
import json
import os
from pathlib import Path
import secrets
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
_owned_sqlite = None


def validate_postgres_target(url: str, credentials: dict) -> None:
    target = urlsplit(url)
    if (target.scheme not in ('postgresql', 'postgresql+psycopg')
            or target.hostname != '127.0.0.1' or target.port != 55433
            or target.path != '/acceptiq_test' or target.username != 'acceptiq_qa'
            or target.password != credentials.get('password') or target.query or target.fragment):
        raise RuntimeError('Destructive tests require the dedicated owned QA database on 127.0.0.1:55433')


def prepare_environment() -> str:
    global _owned_sqlite
    target = os.environ.get('TEST_DATABASE_URL')
    if target:
        credentials_path = ROOT / '.local/phase02/qa.json'
        if not credentials_path.is_file():
            raise RuntimeError('Explicit test database requires local QA ownership configuration')
        validate_postgres_target(target, json.loads(credentials_path.read_text()))
    else:
        directory = Path(tempfile.mkdtemp(prefix='acceptiq-owned-tests-'))
        _owned_sqlite = 'sqlite:///' + (directory / 'tests.db').as_posix()
        target = _owned_sqlite
    for key in ('DATABASE_URL', 'RUNTIME_DATABASE_URL', 'MIGRATION_DATABASE_URL', 'TEST_DATABASE_URL'):
        os.environ[key] = target
    for key in list(os.environ):
        if key.startswith(('SUPABASE_', 'CLOUDFLARE_', 'OPENAI_', 'GEMINI_', 'JIRA_', 'LLAMACPP_', 'SMTP_')):
            os.environ.pop(key)
    os.environ.update(FASTAPI_ENV='development', ENVIRONMENT='development',
                      SECRET_KEY=secrets.token_hex(32), PROJECT_NAME='AcceptIQ isolated tests',
                      FIRST_SUPERUSER='admin-test@example.com', FIRST_SUPERUSER_PASSWORD=secrets.token_urlsafe(32),
                      SMTP_HOST='127.0.0.1', SMTP_PORT='1025', SMTP_TLS='false',
                      ALLOW_EXTERNAL_EMAIL='false', STORAGE_ROOT=tempfile.mkdtemp(prefix='acceptiq-test-storage-'))
    return target


def verify_engine(engine) -> None:
    # Explicit exceptions remain active under python -O, unlike assert guards.
    if engine.url.drivername == 'sqlite':
        if _owned_sqlite is None or str(engine.url) != _owned_sqlite:
            raise RuntimeError('Refusing SQLite database not allocated by this test process')
        return
    credentials = json.loads((ROOT / '.local/phase02/qa.json').read_text())
    validate_postgres_target(engine.url.render_as_string(hide_password=False), credentials)
    from sqlalchemy import text
    with engine.connect() as connection:
        values = connection.execute(text('SELECT token FROM qa_control.ownership')).scalars().all()
    if values != [credentials['ownership']]:
        raise RuntimeError('QA ownership marker does not match; refusing destructive fixture')
