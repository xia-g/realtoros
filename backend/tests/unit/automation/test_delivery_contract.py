"""S7c — delivery contract adaptor test (D3: delivery DEFERRED, B5.6+).

Proves the DURABLE CONTRACT ONLY — no delivery implementation exists and
none is faked (no fake production readiness, no stub worker):

- a request persisted by the production ``SQLAlchemyNotificationGateway`` is
  readable by the documented delivery-scan predicate (org scope + status),
  so ANY future delivery worker (Notification domain, B5.6+) can consume
  automation requests without schema or contract changes;
- the scan is org-isolated (a worker scoped to org A never sees org B rows);
- delivery state (``sent_at`` / ``read_at``) is NEVER touched by Automation —
  after ``create_request`` the row is still awaiting delivery and no delivery
  path was invoked;
- dedup (N4) keeps the scan single-row per request even across retries.

Status vocabulary: the delivery contract NAMES the awaiting state "requested"
(``notification.requested.v1``); the physical column value is ``pending``
(legacy canonical, E11 ``GET /pending``). The scan below uses the physical
value via the single-sourced ``REQUEST_STATUS_PENDING`` constant.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.pool import StaticPool

# ---------------------------------------------------------------------------
# SQLite dialect overrides (test harness only) — PG UUID → VARCHAR(36),
# PG JSONB → JSON (SQLite would otherwise fail to compile the column type).
# ---------------------------------------------------------------------------


@compiles(PG_UUID, "sqlite")
def _pg_uuid_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "VARCHAR(36)"


@compiles(JSONB, "sqlite")
def _jsonb_sqlite(type_, compiler, **kw):  # noqa: ARG001
    return "JSON"


from backend.database import Base  # noqa: E402
import backend.models  # noqa: E402,F401,F403 — register all models
from backend.models.notification import Notification  # noqa: E402

from backend.infrastructure.automation import SQLAlchemyNotificationGateway  # noqa: E402
from backend.infrastructure.automation.notification_gateway import (  # noqa: E402
    REQUEST_STATUS_PENDING,
)
from backend.services.automation.ports import NotificationRequest  # noqa: E402

ORG_A = uuid4()
ORG_B = uuid4()
USER_RECIPIENT = uuid4()
NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)


def _request(*, org: UUID = ORG_A, dedup_key: str | None = "reminder:send:c1") -> NotificationRequest:
    return NotificationRequest(
        notification_type="reminder.sla_warning",
        organization_id=org,
        user_id=USER_RECIPIENT,
        title="Reminder",
        body="body",
        payload={"k": "v"},
        source_aggregate_type="reminder",
        source_aggregate_id=uuid4(),
        deal_id=uuid4(),
        task_id=None,
        workflow_id=None,
        template_key="reminder.sla_warning",
        dedup_key=dedup_key,
        causation_id="cause-1",
        correlation_id="corr-1",
        requested_at=NOW,
    )


#: The documented delivery-scan CONTRACT (S7c §delivery): org-scoped,
#: status-filtered, read-only — a future delivery worker consumes requests
#: through exactly this boundary, never through Automation code:
#:
#:     SELECT ... FROM notifications
#:     WHERE organization_id = :org AND status = 'pending'
#:     ORDER BY requested_at
#:
#: Executed below through the ORM so UUID binding is dialect-correct (native
#: uuid on PG, hex string on SQLite) — the same typed read a worker uses.
#: Columns are selected EXPLICITLY (not the ORM entity): ``row._mapping``
#: then carries column-name keys for the contract-field assertions.
async def _scan(session, *, org: UUID) -> list[dict]:
    result = await session.execute(
        select(
            Notification.id,
            Notification.status,
            Notification.notification_type,
            Notification.organization_id,
            Notification.user_id,
            Notification.title,
            Notification.body,
            Notification.payload,
            Notification.source_aggregate_type,
            Notification.source_aggregate_id,
            Notification.deal_id,
            Notification.template_key,
            Notification.causation_id,
            Notification.correlation_id,
            Notification.requested_at,
            Notification.dedup_key,
            Notification.sent_at,
            Notification.read_at,
        )
        .where(
            Notification.organization_id == org,
            Notification.status == REQUEST_STATUS_PENDING,
        )
        .order_by(Notification.requested_at)
    )
    return [dict(row._mapping) for row in result.all()]


@pytest_asyncio.fixture
async def session():
    eng = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with eng.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(c, tables=[Notification.__table__])
        )
    async with eng.connect() as conn:
        tx = await conn.begin()
        s = AsyncSession(bind=conn, expire_on_commit=False)
        yield s
        await tx.rollback()
        await s.close()
    await eng.dispose()


class TestDeliveryContract:
    async def test_request_readable_by_delivery_scan(self, session) -> None:
        """A persisted automation request is readable by the documented
        delivery-scan (org scope + status) with every contract field intact —
        the durable handoff for a future delivery worker."""
        gw = SQLAlchemyNotificationGateway(session)
        rid = await gw.create_request(_request(dedup_key="reminder:send:c1"))

        rows = await _scan(session, org=ORG_A)
        assert len(rows) == 1
        row = rows[0]
        assert row["id"] == rid
        assert row["status"] == REQUEST_STATUS_PENDING  # contract state "requested"
        assert row["notification_type"] == "reminder.sla_warning"
        assert row["organization_id"] == ORG_A
        assert row["user_id"] == USER_RECIPIENT  # resolved recipient (N3)
        assert row["title"] == "Reminder"
        assert row["body"] == "body"
        assert row["payload"] == {"k": "v"}
        assert row["source_aggregate_type"] == "reminder"
        assert row["template_key"] == "reminder.sla_warning"
        assert row["causation_id"] == "cause-1"
        assert row["correlation_id"] == "corr-1"
        assert row["requested_at"] is not None  # I18 UTC moment
        # Org-namespaced stored dedup key (N4, org-local scope) — a worker can
        # group retries by it without cross-org collisions.
        assert row["dedup_key"] == f"{ORG_A}:reminder:send:c1"

    async def test_delivery_scan_org_scope_isolated(self, session) -> None:
        """Org isolation (I28): an org-A scoped scan never sees org-B rows."""
        gw = SQLAlchemyNotificationGateway(session)
        await gw.create_request(_request(org=ORG_A, dedup_key="a:1"))
        await gw.create_request(_request(org=ORG_A, dedup_key="a:2"))
        await gw.create_request(_request(org=ORG_B, dedup_key="b:1"))

        rows_a = await _scan(session, org=ORG_A)
        rows_b = await _scan(session, org=ORG_B)
        assert len(rows_a) == 2
        assert len(rows_b) == 1
        assert {r["organization_id"] for r in rows_a} == {ORG_A}
        assert {r["organization_id"] for r in rows_b} == {ORG_B}

    async def test_delivery_never_invoked_by_automation(self, session) -> None:
        """Automation persists the request and stops: no delivery state is
        written (status stays pending, sent_at/read_at NULL) — the contract
        test itself calls NO delivery path (D3: deferred, nothing to call)."""
        gw = SQLAlchemyNotificationGateway(session)
        await gw.create_request(_request(dedup_key="no-delivery"))
        rows = await _scan(session, org=ORG_A)
        assert len(rows) == 1
        row = rows[0]
        assert row["status"] == REQUEST_STATUS_PENDING
        assert row["sent_at"] is None
        assert row["read_at"] is None

    async def test_dedup_keeps_scan_single_row_per_request(self, session) -> None:
        """N4 retry contract: repeated commands return the same request, so a
        delivery worker scanning by status + org sees EXACTLY ONE row per
        request — no duplicate delivery risk from execution retries."""
        gw = SQLAlchemyNotificationGateway(session)
        req = _request(dedup_key="reminder:send:c2")
        rid1 = await gw.create_request(req)
        rid2 = await gw.create_request(req)  # idempotent retry
        assert rid1 == rid2
        rows = await _scan(session, org=ORG_A)
        assert len(rows) == 1
        assert rows[0]["id"] == rid1

    async def test_no_fake_delivery_worker_in_automation_path(self, session) -> None:
        """D3 guard: the automation path contains NO delivery implementation —
        the gateway is command-only (create_request returns an id; nothing
        delivers). The scan proves readability WITHOUT any delivery code."""
        gw = SQLAlchemyNotificationGateway(session)
        rid = await gw.create_request(_request(dedup_key="guard"))
        # Command-only port: create_request is the ONLY public write method.
        public = {m for m in dir(gw) if not m.startswith("_")}
        assert public <= {"create_request"}
        assert rid is not None
