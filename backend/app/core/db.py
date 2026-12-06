from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine, select

from app import crud
from app.core.config import settings
from app.models import User, UserCreate

db_url_str = str(settings.RUNTIME_DATABASE_URL or settings.DATABASE_URL)
engine_kwargs = {"pool_pre_ping": not settings.IS_SERVERLESS}

if not db_url_str.startswith("sqlite"):
    if settings.IS_SERVERLESS:
        # Release Supabase session-mode connections immediately between serverless requests
        # so warm Lambdas across deployments cannot exhaust Supavisor's pool_size limit.
        engine_kwargs["poolclass"] = NullPool
    else:
        engine_kwargs.update({
            "pool_size": settings.DATABASE_POOL_SIZE,
            "max_overflow": settings.DATABASE_MAX_OVERFLOW,
            "pool_timeout": settings.DATABASE_POOL_TIMEOUT,
            "pool_recycle": settings.DATABASE_POOL_RECYCLE,
        })
    connect_args = {"connect_timeout": 15}
    ca_cert = settings.get_ssl_ca_path()
    if ca_cert and any(
        domain in db_url_str for domain in ("supabase.co", "pooler.supabase.com")
    ):
        connect_args["sslmode"] = "verify-full"
        connect_args["sslrootcert"] = str(ca_cert)
    elif settings.DATABASE_SSL_REQUIRE or any(
        domain in db_url_str for domain in ("supabase.co", "pooler.supabase.com")
    ):
        connect_args["sslmode"] = "require"
    if connect_args:
        engine_kwargs["connect_args"] = connect_args

engine = create_engine(db_url_str, **engine_kwargs)


# make sure all SQLModel models are imported (app.models) before initializing DB
# otherwise, SQLModel might fail to initialize relationships properly
# for more details: https://github.com/fastapi/full-stack-fastapi-template/issues/28


def init_db(session: Session) -> None:
    if not settings.FIRST_SUPERUSER or not settings.FIRST_SUPERUSER_PASSWORD:
        return

    user = session.exec(
        select(User).where(User.email == settings.FIRST_SUPERUSER)
    ).first()
    if not user:
        user_in = UserCreate(
            email=settings.FIRST_SUPERUSER,
            password=settings.FIRST_SUPERUSER_PASSWORD,
            is_superuser=True,
        )
        user = crud.create_user(session=session, user_create=user_in)
    elif user and settings.FIRST_SUPERUSER_PASSWORD:
        user.hashed_password = crud.get_password_hash(settings.FIRST_SUPERUSER_PASSWORD)
        session.add(user)
        session.commit()
