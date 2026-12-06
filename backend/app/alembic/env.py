import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
assert config.config_file_name is not None
fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
# target_metadata = None

from app.models import SQLModel  # noqa
from app.modules.organizations import models  # noqa
from app.modules.requirements import models as req_models  # noqa
from app.modules.releases import models as rel_models  # noqa
from app.modules.evidence import models as evi_models  # noqa
from app.modules.issues import models as issue_models  # noqa
from app.modules.signoff import models as signoff_models  # noqa
from app.core.config import settings # noqa

target_metadata = SQLModel.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def get_url():
    if getattr(settings, "MIGRATION_DATABASE_URL", None):
        return str(settings.MIGRATION_DATABASE_URL)
    return str(settings.DATABASE_URL)


def run_migrations_offline():
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = get_url()
    context.configure(
        url=url, target_metadata=target_metadata, literal_binds=True, compare_type=True
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    configuration = config.get_section(config.config_ini_section)
    assert configuration is not None
    url = get_url()
    configuration["sqlalchemy.url"] = url
    connect_args = {}
    ca_cert = getattr(settings, "get_ssl_ca_path", lambda: None)()
    if ca_cert and any(d in url for d in ("supabase.co", "pooler.supabase.com")):
        connect_args["sslmode"] = "verify-full"
        connect_args["sslrootcert"] = str(ca_cert)
    elif getattr(settings, "DATABASE_SSL_REQUIRE", False) or any(d in url for d in ("supabase.co", "pooler.supabase.com")):
        connect_args["sslmode"] = "require"

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, compare_type=True
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
