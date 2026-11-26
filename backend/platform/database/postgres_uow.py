"""PostgreSQL Unit of Work with atomic outbox staging and tenant session binding."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, List, Optional
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.database import async_session_factory
from backend.platform.database.uow import UnitOfWork


class PostgresUnitOfWork:
    """PostgreSQL Unit of Work satisfying the UnitOfWork protocol.
    
    Provides:
    1. Transactional boundary across all aggregate repository mutations.
    2. Tenant session context binding via app.bind_session() on entry and app.clear_session() on exit.
    3. Atomic staging of domain events into outbox.outbox_events in the SAME transaction.
    4. Clean rollback on exception or explicit rollback() call.
    """

    def __init__(
        self,
        session_factory: Optional[async_sessionmaker[AsyncSession]] = None,
        tenant_id: Optional[UUID] = None,
        user_id: Optional[UUID] = None,
        actor_type: str = "SERVICE",
        service_id: str = "uow_runtime",
    ):
        self._session_factory = session_factory or async_session_factory
        self._tenant_id = tenant_id
        self._user_id = user_id
        self._actor_type = actor_type
        self._service_id = service_id
        
        self.session: Optional[AsyncSession] = None
        self._staged_events: List[Any] = []
        self._is_committed: bool = False
        self._is_rolled_back: bool = False
        self._owns_session: bool = True

    @classmethod
    def from_session(
        cls,
        session: AsyncSession,
        tenant_id: Optional[UUID] = None,
        user_id: Optional[UUID] = None,
        actor_type: str = "SERVICE",
        service_id: str = "uow_runtime",
    ) -> PostgresUnitOfWork:
        """Create a Unit of Work using an existing active session."""
        uow = cls(
            tenant_id=tenant_id,
            user_id=user_id,
            actor_type=actor_type,
            service_id=service_id,
        )
        uow.session = session
        uow._owns_session = False
        return uow

    async def __aenter__(self) -> PostgresUnitOfWork:
        self._is_committed = False
        self._is_rolled_back = False
        self._staged_events.clear()

        if self.session is None:
            self.session = self._session_factory()
            self._owns_session = True

        # Bind session context if tenant_id is provided.
        # `app.bind_session` writes app.current_tenant_id / current_user_id /
        # current_actor_type into the transaction scope; every RLS policy and
        # the audit trigger (app.fn_audit_entity_changes) read them from there.
        # Getting actor_type wrong silently degrades actor attribution to NULL,
        # so the caller must pass the *authenticated* actor type.
        if self._tenant_id is not None:
            if self._actor_type == "USER":
                if self._user_id is None:
                    raise ValueError("PostgresUnitOfWork: actor_type USER requires user_id")
                bind_user_id = str(self._user_id)
                bind_service_id = None
            else:
                if not self._service_id or not self._service_id.strip():
                    raise ValueError(
                        f"PostgresUnitOfWork: actor_type {self._actor_type} requires a non-empty service_id"
                    )
                bind_user_id = None
                bind_service_id = self._service_id

            await self.session.execute(
                text("SELECT app.bind_session(:tenant_id, :user_id, :actor_type, :service_id)"),
                {
                    "tenant_id": str(self._tenant_id),
                    "user_id": bind_user_id,
                    "actor_type": self._actor_type,
                    "service_id": bind_service_id,
                },
            )

        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        try:
            if exc_type is not None:
                await self.rollback()
        finally:
            if self.session is not None and self._owns_session:
                try:
                    await self.session.execute(text("SELECT app.clear_session()"))
                except Exception:
                    pass
                await self.session.close()

    def stage_event(self, event: Any) -> None:
        """Stage a domain event to be atomically inserted into outbox upon commit."""
        self._staged_events.append(event)

    async def commit(self) -> None:
        """Atomically persist staged outbox events and commit the database transaction."""
        if self._is_rolled_back:
            raise RuntimeError("Cannot commit a transaction that has been rolled back.")

        if self.session is None:
            raise RuntimeError("Cannot commit without an active database session.")

        # 1. Flush staged events to outbox.outbox_events
        for ev in self._staged_events:
            event_id = getattr(ev, "event_id", None) or uuid4()
            occurred_at = getattr(ev, "occurred_at", None) or datetime.now(timezone.utc)
            tenant_id = getattr(ev, "tenant_id", None) or self._tenant_id
            aggregate_type = getattr(ev, "aggregate_type", "Unknown")
            aggregate_id = getattr(ev, "aggregate_id", None) or uuid4()
            event_type = getattr(ev, "event_type", type(ev).__name__)
            event_version = str(getattr(ev, "event_version", "1.0.0"))
            payload = getattr(ev, "payload", {})
            causation_id = getattr(ev, "causation_id", None)
            correlation_id = getattr(ev, "correlation_id", None)

            # Monotonic sequence allocation via aggregate_sequences
            seq_val = await self.session.scalar(
                text("""
                    INSERT INTO outbox.aggregate_sequences (aggregate_id, last_seq, updated_at)
                    VALUES (:aggregate_id, 1, clock_timestamp())
                    ON CONFLICT (aggregate_id)
                    DO UPDATE SET last_seq = outbox.aggregate_sequences.last_seq + 1,
                                  updated_at = clock_timestamp()
                    RETURNING last_seq;
                """),
                {
                    "aggregate_id": str(aggregate_id),
                },
            ) or 1

            # Insert into partitioned outbox.outbox_events
            await self.session.execute(
                text("""
                    INSERT INTO outbox.outbox_events (
                        event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
                        event_type, event_version, event_payload, causation_id, correlation_id,
                        status, attempts, next_attempt_at
                    ) VALUES (
                        :event_id, :occurred_at, :tenant_id, :aggregate_type, :aggregate_id, :aggregate_seq,
                        :event_type, :event_version, :event_payload, :causation_id, :correlation_id,
                        'PENDING', 0, clock_timestamp()
                    );
                """),
                {
                    "event_id": str(event_id),
                    "occurred_at": occurred_at,
                    "tenant_id": str(tenant_id),
                    "aggregate_type": aggregate_type,
                    "aggregate_id": str(aggregate_id),
                    "aggregate_seq": seq_val,
                    "event_type": event_type,
                    "event_version": event_version,
                    "event_payload": json.dumps(payload, default=str),
                    "causation_id": str(causation_id) if causation_id else None,
                    "correlation_id": str(correlation_id) if correlation_id else None,
                },
            )

        self._staged_events.clear()

        # 2. Commit transaction
        await self.session.commit()
        self._is_committed = True

        # 3. Clear session
        try:
            await self.session.execute(text("SELECT app.clear_session()"))
        except Exception:
            pass

    async def rollback(self) -> None:
        """Roll back transaction and discard staged events."""
        self._staged_events.clear()
        if self.session is not None:
            await self.session.rollback()
            try:
                await self.session.execute(text("SELECT app.clear_session()"))
            except Exception:
                pass
        self._is_rolled_back = True

    @property
    def is_committed(self) -> bool:
        return self._is_committed

    @property
    def is_rolled_back(self) -> bool:
        return self._is_rolled_back
