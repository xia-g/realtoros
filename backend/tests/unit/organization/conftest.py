"""Shared fixtures for OM.P2 tests (repositories / services / events).

Runs on in-memory SQLite (aiosqlite + StaticPool) with the
``public.organization_members`` table created from ORM metadata and
``event_outbox`` from raw DDL (its JSONB columns have no SQLite compile path,
matching the project's raw-SQL outbox writes — deal_lifecycle_service).
PostgreSQL ``UUID`` columns compile to VARCHAR(36) via a dialect override.

``file_engine`` (NullPool, temp file) is used only by the flush-only /
no-internal-commit tests: a separate connection cannot see uncommitted rows,
proving repositories/services never commit.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import NullPool, StaticPool

# ---------------------------------------------------------------------------
# SQLite dialect override for PG UUID columns (test harness only — models and
# adapters are untouched; production runs on PostgreSQL).
# ---------------------------------------------------------------------------


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403 — register all models
from backend.models.organization_member import OrganizationMember  # noqa: E402
from backend.services.organization.repositories import (  # noqa: E402
    OrganizationMembershipRecord,
)

#: event_outbox DDL — mirrors backend/models/event_outbox.py column-for-column
#: (payload/metadata are TEXT on SQLite since JSONB is PG-only).
EVENT_OUTBOX_DDL = """
CREATE TABLE event_outbox (
    id              VARCHAR(36) NOT NULL UNIQUE,
    event_type      VARCHAR(100) NOT NULL,
    aggregate_type  VARCHAR(50) NOT NULL,
    aggregate_id    VARCHAR(255) NOT NULL,
    payload         TEXT NOT NULL,
    metadata        TEXT NOT NULL,
    created_at      DATETIME,
    published_at    DATETIME,
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    status          VARCHAR(20) NOT NULL DEFAULT 'pending'
)
"""

ORG_MEMBERS_TABLES = [OrganizationMember.__table__]


def utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(timezone.utc)


NOW = utc("2026-08-05T12:00:00Z")


@pytest_asyncio.fixture
async def engine():
    """In-memory SQLite — one shared connection (StaticPool)."""
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=ORG_MEMBERS_TABLES))
        await conn.execute(text(EVENT_OUTBOX_DDL))
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def file_engine(tmp_path):
    """File-backed SQLite with a fresh connection per checkout (NullPool).

    Used to prove flush-only / no-internal-commit behavior: a second
    connection cannot observe uncommitted rows.
    """
    db_path = tmp_path / "org_members_test.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_path}", poolclass=NullPool)
    async with eng.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=ORG_MEMBERS_TABLES))
        await conn.execute(text(EVENT_OUTBOX_DDL))
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine):
    """Outer transaction — rolled back at teardown (no cross-test leakage)."""
    async with engine.connect() as conn:
        tx = await conn.begin()
        s = AsyncSession(bind=conn, expire_on_commit=False)
        yield s
        await tx.rollback()
        await s.close()


def make_record(
    org: UUID | None = None,
    user: UUID | None = None,
    *,
    role_code: str = "manager",
    status: str = "active",
    version: int = 1,
    **kw,
) -> OrganizationMembershipRecord:
    """Record factory — aware UTC timestamps by default (I18).

    Lifecycle timestamps are derived from ``status`` so rows always satisfy
    ``ck_org_members_lifecycle_timestamps`` (freeze §4): suspended → suspended_at,
    revoked → revoked_at, archived → revoked_at + archived_at.
    """
    suspended_at = kw.pop("suspended_at", NOW if status == "suspended" else None)
    revoked_at = kw.pop("revoked_at", NOW if status in ("revoked", "archived") else None)
    archived_at = kw.pop("archived_at", NOW if status == "archived" else None)
    return OrganizationMembershipRecord(
        id=kw.pop("id", uuid4()),
        organization_id=org or uuid4(),
        user_id=user or uuid4(),
        role_code=role_code,
        status=status,
        version=version,
        joined_at=kw.pop("joined_at", NOW),
        suspended_at=suspended_at,
        revoked_at=revoked_at,
        archived_at=archived_at,
        created_at=kw.pop("created_at", NOW),
        updated_at=kw.pop("updated_at", NOW),
        **kw,
    )
