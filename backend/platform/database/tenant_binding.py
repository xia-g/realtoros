"""
Shared tenant context binding helpers for both SQLAlchemy and asyncpg paths.

Provides a single source of truth for binding/unbinding the PostgreSQL
session-level tenant context (``app.current_tenant_id``, ``app.current_user_id``,
``app.current_actor_type``, ``app.current_service_id``) via ``app.bind_session()``
and ``app.clear_session()``.

All tenant-scoped tables in the ``app`` schema have FORCE RLS policies that
resolve ``app.require_tenant_id()`` from these settings, so binding must happen
*before* any tenant-scoped query and *within* the same transaction (the settings
use ``is_local=true`` so they are scoped to the current transaction).
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
import asyncpg

__all__ = [
    "bind_sqlalchemy_session",
    "clear_sqlalchemy_session",
    "bind_asyncpg_connection",
    "clear_asyncpg_connection",
    "stage_outbox_event_sqlalchemy",
    "stage_outbox_event_asyncpg",
    "stage_outbox_event_psycopg2",
    "ActorContext",
]


class ActorContext:
    """Resolved authenticated actor + tenant context for a request.

    Attributes:
        tenant_id: Authenticated tenant UUID (from JWT ``tid`` claim).
        user_id: Authenticated user UUID (from JWT ``sub`` claim, USER actors only).
        actor_type: ``USER`` | ``SERVICE`` | ``WORKER``.
        service_id: Service identifier for SERVICE/WORKER actors.
    """

    __slots__ = ("tenant_id", "user_id", "actor_type", "service_id")

    def __init__(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID] = None,
        actor_type: str = "USER",
        service_id: Optional[str] = None,
    ):
        if actor_type == "USER" and user_id is None:
            raise ValueError("ActorContext: actor_type USER requires user_id")
        if actor_type in ("SERVICE", "WORKER") and (not service_id or not service_id.strip()):
            raise ValueError(f"ActorContext: actor_type {actor_type} requires non-empty service_id")
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.actor_type = actor_type
        self.service_id = service_id


async def bind_sqlalchemy_session(
    session: AsyncSession,
    actor: ActorContext,
) -> None:
    """Bind tenant + actor context to a SQLAlchemy async session.

    Calls ``app.bind_session()`` which sets session-level (transaction-local)
    GUCs that RLS policies and audit triggers read from.
    """
    bind_user_id = str(actor.user_id) if actor.user_id is not None else None
    bind_service_id = actor.service_id if actor.actor_type in ("SERVICE", "WORKER") else None

    await session.execute(
        text(
            "SELECT app.bind_session(:tenant_id, :user_id, :actor_type, :service_id)"
        ),
        {
            "tenant_id": str(actor.tenant_id),
            "user_id": bind_user_id,
            "actor_type": actor.actor_type,
            "service_id": bind_service_id,
        },
    )


async def clear_sqlalchemy_session(session: AsyncSession) -> None:
    """Clear tenant context from a SQLAlchemy session (best-effort)."""
    try:
        await session.execute(text("SELECT app.clear_session()"))
    except Exception:
        pass


async def bind_asyncpg_connection(
    conn: asyncpg.Connection,
    actor: ActorContext,
) -> None:
    """Bind tenant + actor context to an asyncpg connection via ``app.bind_session()``."""
    bind_user_id = str(actor.user_id) if actor.user_id is not None else None
    bind_service_id = actor.service_id if actor.actor_type in ("SERVICE", "WORKER") else None

    await conn.execute(
        "SELECT app.bind_session($1, $2, $3, $4)",
        str(actor.tenant_id),
        bind_user_id,
        actor.actor_type,
        bind_service_id,
    )


async def clear_asyncpg_connection(conn: asyncpg.Connection) -> None:
    """Clear tenant context from an asyncpg connection (best-effort)."""
    try:
        await conn.execute("SELECT app.clear_session()")
    except Exception:
        pass


async def stage_outbox_event_sqlalchemy(
    session: AsyncSession,
    *,
    aggregate_type: str,
    aggregate_id: UUID,
    event_type: str,
    payload: dict,
    tenant_id: UUID,
    event_id: Optional[UUID] = None,
    occurred_at=None,
    causation_id: Optional[UUID] = None,
    correlation_id: Optional[UUID] = None,
    event_version: str = "1.0.0",
) -> None:
    """Stage a domain event into outbox.outbox_events within the current SQLAlchemy transaction.

    Uses the same aggregate_sequences monotonic sequence allocation as
    PostgresUnitOfWork.commit().
    """
    from uuid import uuid4
    from datetime import datetime, timezone
    import json

    eid = event_id or uuid4()
    ts = occurred_at or datetime.now(timezone.utc)
    seq = await session.scalar(
        text(
            """
            INSERT INTO outbox.aggregate_sequences (aggregate_id, last_seq, updated_at)
            VALUES (:aggregate_id, 1, clock_timestamp())
            ON CONFLICT (aggregate_id)
            DO UPDATE SET last_seq = outbox.aggregate_sequences.last_seq + 1,
                          updated_at = clock_timestamp()
            RETURNING last_seq;
            """
        ),
        {"aggregate_id": str(aggregate_id)},
    ) or 1

    await session.execute(
        text(
            """
            INSERT INTO outbox.outbox_events (
                event_id, occurred_at, tenant_id, aggregate_type, aggregate_id,
                aggregate_seq, event_type, event_version, event_payload,
                causation_id, correlation_id, status, attempts, next_attempt_at
            ) VALUES (
                :event_id, :occurred_at, :tenant_id, :aggregate_type, :aggregate_id,
                :aggregate_seq, :event_type, :event_version, :event_payload,
                :causation_id, :correlation_id, 'PENDING', 0, clock_timestamp()
            );
            """
        ),
        {
            "event_id": str(eid),
            "occurred_at": ts,
            "tenant_id": str(tenant_id),
            "aggregate_type": aggregate_type,
            "aggregate_id": str(aggregate_id),
            "aggregate_seq": seq,
            "event_type": event_type,
            "event_version": event_version,
            "event_payload": json.dumps(payload, default=str),
            "causation_id": str(causation_id) if causation_id else None,
            "correlation_id": str(correlation_id) if correlation_id else None,
        },
    )


async def stage_outbox_event_asyncpg(
    conn: asyncpg.Connection,
    *,
    aggregate_type: str,
    aggregate_id: UUID,
    event_type: str,
    payload: dict,
    tenant_id: UUID,
    event_id: Optional[UUID] = None,
    occurred_at=None,
    causation_id: Optional[UUID] = None,
    correlation_id: Optional[UUID] = None,
    event_version: str = "1.0.0",
) -> None:
    """Stage a domain event into outbox.outbox_events within the current asyncpg transaction."""
    from uuid import uuid4
    from datetime import datetime, timezone
    import json

    eid = event_id or uuid4()
    ts = occurred_at or datetime.now(timezone.utc)

    seq = await conn.fetchval(
        """
        INSERT INTO outbox.aggregate_sequences (aggregate_id, last_seq, updated_at)
        VALUES ($1, 1, clock_timestamp())
        ON CONFLICT (aggregate_id)
        DO UPDATE SET last_seq = outbox.aggregate_sequences.last_seq + 1,
                      updated_at = clock_timestamp()
        RETURNING last_seq;
        """,
        str(aggregate_id),
    ) or 1

    await conn.execute(
        """
        INSERT INTO outbox.outbox_events (
            event_id, occurred_at, tenant_id, aggregate_type, aggregate_id,
            aggregate_seq, event_type, event_version, event_payload,
            causation_id, correlation_id, status, attempts, next_attempt_at
        ) VALUES (
            $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, 'PENDING', 0, clock_timestamp()
        );
        """,
        str(eid),
        ts,
        str(tenant_id),
        aggregate_type,
        str(aggregate_id),
        seq,
        event_type,
        event_version,
        json.dumps(payload, default=str),
        str(causation_id) if causation_id else None,
        str(correlation_id) if correlation_id else None,
    )


def stage_outbox_event_psycopg2(
    conn,
    *,
    aggregate_type: str,
    aggregate_id: UUID,
    event_type: str,
    payload: dict,
    tenant_id: UUID,
    event_id: Optional[UUID] = None,
    occurred_at=None,
    causation_id: Optional[UUID] = None,
    correlation_id: Optional[UUID] = None,
    event_version: str = "1.0.0",
) -> None:
    """Stage a domain event into outbox.outbox_events on a synchronous psycopg2 connection.

    Same contract as ``stage_outbox_event_asyncpg``: the row is written in the
    caller's open transaction and commits or rolls back with the domain mutation.
    """
    from uuid import uuid4
    from datetime import datetime, timezone
    import json

    eid = event_id or uuid4()
    ts = occurred_at or datetime.now(timezone.utc)

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO outbox.aggregate_sequences (aggregate_id, last_seq, updated_at)
            VALUES (%s, 1, clock_timestamp())
            ON CONFLICT (aggregate_id)
            DO UPDATE SET last_seq = outbox.aggregate_sequences.last_seq + 1,
                          updated_at = clock_timestamp()
            RETURNING last_seq;
            """,
            (str(aggregate_id),),
        )
        seq = cur.fetchone()[0]

        cur.execute(
            """
            INSERT INTO outbox.outbox_events (
                event_id, occurred_at, tenant_id, aggregate_type, aggregate_id,
                aggregate_seq, event_type, event_version, event_payload,
                causation_id, correlation_id, status, attempts, next_attempt_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'PENDING', 0, clock_timestamp()
            );
            """,
            (
                str(eid),
                ts,
                str(tenant_id),
                aggregate_type,
                str(aggregate_id),
                seq,
                event_type,
                event_version,
                json.dumps(payload, default=str),
                str(causation_id) if causation_id else None,
                str(correlation_id) if correlation_id else None,
            ),
        )
