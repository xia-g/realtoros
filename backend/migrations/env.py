import asyncio
from logging.config import fileConfig

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from alembic import context

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.models import *  # noqa: F401, F403 — register all models
from backend.database import Base

target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def ensure_version_table(connection: Connection) -> None:
    """Ensure the Alembic version table can hold long revision IDs.

    Alembic's default version_num column is VARCHAR(32), but revision IDs
    like "009_add_deal_checkpoints_and_doc_reqs" (37 chars) overflow it.
    Production databases were widened to VARCHAR(64) manually; this guard
    makes the same fix automatic for fresh databases and is a no-op when
    the table already exists with a wider column.

    IMPORTANT: this runs on a SEPARATE connection (see run_async_migrations).
    Previously it ran with ``isolation_level="AUTOCOMMIT"`` on the migration
    connection itself, which leaked autocommit into Alembic's migration
    transaction — a failed migration then left partially-applied DDL behind
    instead of rolling back. On a dedicated connection the isolation setting
    cannot affect migration atomicity.
    """
    from sqlalchemy import text as sa_text

    ac = connection.execution_options(isolation_level="AUTOCOMMIT")
    ac.execute(
        sa_text(
            "CREATE TABLE IF NOT EXISTS alembic_version "
            "(version_num VARCHAR(64) NOT NULL, PRIMARY KEY (version_num))"
        )
    )
    ac.execute(
        sa_text(
            "ALTER TABLE alembic_version ALTER COLUMN version_num TYPE VARCHAR(64)"
        )
    )


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    # Version-table guard on its OWN connection: the guard needs AUTOCOMMIT,
    # and setting it on the migration connection leaks autocommit into the
    # migration transaction, breaking transactional DDL (see ensure_version_table).
    async with connectable.connect() as guard_connection:
        await guard_connection.run_sync(ensure_version_table)

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
