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


# ── Target safety guard ──────────────────────────────────────────────────
# Runs before ANY Alembic action that could create or alter objects (including
# ensure_version_table). Without an explicit URL and a matching allowlist we
# refuse to start — an implicit URL can point at production.
import os
from urllib.parse import parse_qs, unquote, urlparse


def _fail(message: str) -> "NoReturn":  # noqa: F821
    raise SystemExit(f"[alembic-guard] {message}")


def _target(url: str) -> tuple[str, str, str]:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    host = (query.get("host") or [""])[0] or parsed.hostname or ""
    port = (query.get("port") or [""])[0] or (str(parsed.port) if parsed.port else "")
    return unquote(host), port, unquote(parsed.path.lstrip("/"))


def resolve_url() -> str:
    url = (os.environ.get("ALEMBIC_DATABASE_URL") or "").strip()
    if not url:
        _fail(
            "ALEMBIC_DATABASE_URL is not set. Refusing to run: an implicit URL "
            "could point at production."
        )
    return url


def assert_url_allowed(url: str) -> None:
    """Layer 1 (pre-connection): URL must be an allowlisted unix-socket or approved loopback TCP target."""
    host, port, db = _target(url)
    allow_tcp = os.environ.get("ALEMBIC_ALLOW_TCP") == "1"
    allow_host = os.environ.get("ALEMBIC_ALLOW_HOST") or ""
    allow_db = os.environ.get("ALEMBIC_ALLOW_DB") or ""
    allow_port = os.environ.get("ALEMBIC_ALLOW_PORT") or ""

    if allow_tcp:
        # Strict TCP allowlist: only exact 127.0.0.1 loopback target is authorized
        if allow_host != "127.0.0.1":
            _fail(f"ALEMBIC_ALLOW_HOST must be exactly '127.0.0.1', got {allow_host!r}.")
        if host != "127.0.0.1":
            _fail(f"target host {host!r} != allowed TCP host '127.0.0.1'.")
        if not (allow_db and allow_port):
            _fail("ALEMBIC_ALLOW_DB and ALEMBIC_ALLOW_PORT must both be set explicitly for TCP.")
        if port != allow_port or port != "5432":
            _fail(f"target port {port!r} != allowed port {allow_port!r} (expected '5432').")
        if db != allow_db or db != "realtoros":
            _fail(f"target database {db!r} != allowed database {allow_db!r} (expected 'realtoros').")
        print(f"[alembic-guard] target ok (authorized loopback TCP): host={host} port={port} db={db}")
        return

    # Default Unix socket path
    allow_dir = (os.environ.get("ALEMBIC_ALLOW_SOCKET_DIR") or "").rstrip("/")
    if not (allow_dir and allow_db and allow_port):
        _fail(
            "ALEMBIC_ALLOW_SOCKET_DIR, ALEMBIC_ALLOW_DB and ALEMBIC_ALLOW_PORT "
            "must all be set explicitly."
        )
    if not host.startswith("/"):
        _fail(f"target host {host!r} is not a unix socket path; TCP targets are refused.")
    if not (host == allow_dir or host.startswith(allow_dir + "/")):
        _fail(f"socket path {host!r} is outside allowlist directory {allow_dir!r}.")
    if port != allow_port:
        _fail(f"target port {port!r} != allowed port {allow_port!r}.")
    if db != allow_db:
        _fail(f"target database {db!r} != allowed database {allow_db!r}.")
    print(f"[alembic-guard] target ok: host={host} port={port} db={db}")


async def assert_cluster_identity(connection) -> None:
    """Layer 2 (post-connect, pre-DDL): the cluster itself must be the expected one."""
    from sqlalchemy import text as sa_text

    allow_tcp = os.environ.get("ALEMBIC_ALLOW_TCP") == "1"

    row = (
        await connection.execute(
            sa_text(
                "SELECT current_database() AS db, "
                "current_user AS usr, "
                "inet_server_addr()::text AS addr, "
                "inet_server_port() AS srv_port, "
                "pg_postmaster_start_time()::text AS started"
            )
        )
    ).mappings().one()

    # Query data_directory with explicit SQLSTATE 42501 handling
    datadir = None
    sp = await connection.begin_nested()
    try:
        datadir_res = await connection.execute(sa_text("SELECT current_setting('data_directory')"))
        datadir = datadir_res.scalar()
        await sp.commit()
    except Exception as exc:
        await sp.rollback()
        orig = getattr(exc, "orig", exc)
        sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
        if allow_tcp and (sqlstate == "42501" or "42501" in str(exc) or "permission denied to examine" in str(exc).lower()):
            datadir = None
        else:
            raise

    if allow_tcp:
        allowed_db = os.environ.get("ALEMBIC_ALLOW_DB")
        # The allowed database is the single source of truth: a fresh database is
        # provisioned under a temporary name ("realtoros_dev") and renamed only
        # after its schema is verified, so a hardcoded literal here made that
        # documented flow impossible.
        if not allowed_db or row["db"] != allowed_db:
            _fail(
                f"connected database {row['db']!r} != allowed database {allowed_db!r} "
                "(set ALEMBIC_ALLOW_DB)."
            )
        allowed_user = os.environ.get("ALEMBIC_ALLOW_USER", "realtoros")
        if row["usr"] != allowed_user:
            _fail(f"connected user {row['usr']!r} != {allowed_user!r}.")
        addr = (row["addr"] or "").split("/")[0]
        if addr not in ("127.0.0.1", "::1"):
            _fail(f"server address {row['addr']!r} is not loopback.")
        if row["srv_port"] != 5432 or str(row["srv_port"]) != os.environ.get("ALEMBIC_ALLOW_PORT"):
            _fail(f"server port {row['srv_port']!r} != 5432.")
        print(
            f"[alembic-guard] cluster ok (loopback TCP): db={row['db']} user={row['usr']} "
            f"addr={row['addr']} port={row['srv_port']} started={row['started']}"
        )
        return

    # Unix-socket verification (previous behavior)
    expect_dir = (os.environ.get("ALEMBIC_EXPECT_DATA_DIR") or "").rstrip("/")
    if not expect_dir:
        _fail("ALEMBIC_EXPECT_DATA_DIR is not set; cannot prove the cluster identity.")
    if row["addr"] is not None:
        _fail(f"server listens on TCP ({row['addr']}); socket-only targets are required.")
    if not datadir or not str(datadir).startswith(expect_dir):
        _fail(f"cluster data_directory {datadir!r} is not under {expect_dir!r}.")
    if row["db"] != os.environ.get("ALEMBIC_ALLOW_DB"):
        _fail(f"connected database {row['db']!r} != allowed database.")
    print(
        f"[alembic-guard] cluster ok: db={row['db']} started={row['started']} "
        f"datadir={datadir}"
    )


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
    print("[alembic-guard] offline mode: SQL is generated only, no connection is made; "
          "this does NOT prove a clean install.")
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
    section = dict(config.get_section(config.config_ini_section, {}))
    section["sqlalchemy.url"] = resolve_url()
    connectable = async_engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    # Version-table guard on its OWN connection: the guard needs AUTOCOMMIT,
    # and setting it on the migration connection leaks autocommit into the
    # migration transaction, breaking transactional DDL (see ensure_version_table).
    # Layer 2 on a throwaway connection: it autobegins a transaction, and
    # ensure_version_table needs a pristine connection for AUTOCOMMIT.
    async with connectable.connect() as identity_connection:
        await assert_cluster_identity(identity_connection)

    async with connectable.connect() as guard_connection:
        await guard_connection.run_sync(ensure_version_table)

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""

    asyncio.run(run_async_migrations())


_resolved_url = resolve_url()
assert_url_allowed(_resolved_url)
config.set_main_option("sqlalchemy.url", _resolved_url)

if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
