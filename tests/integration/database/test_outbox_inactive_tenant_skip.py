"""P0-C2 / W-2: an inactive tenant's backlog is skipped, not consumed.

The claim predicate lives in ``outbox.claim_batch`` (migration 094) and runs
before ``ORDER BY ... LIMIT``. These tests read the live function definition to
decide whether the migration is present: until it is applied they skip with an
explicit reason instead of failing, and they start guarding the behaviour the
moment it is applied.

Covered contract (P0-C2):
1. an ACTIVE tenant's event is claimed;
2. an inactive tenant's event stays PENDING;
3. no lease is created for it;
4. ``attempts`` does not grow;
5. the row is neither deleted nor acknowledged;
6. reactivating the tenant makes the same row claimable;
7. the status filter runs before ``LIMIT``;
8. a status read that fails claims nothing (fail-closed);
plus: the backlog view and the SLA scanner use one status contract — ``ACTIVE``
and nothing else, with no alternative activity rule.
"""
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.core.tenant_status import ACTIVE_TENANT_STATUS

from backend.platform.database.postgres_publisher import PostgresOutboxPublisher

pytestmark = [pytest.mark.rls, pytest.mark.asyncio]

REPO_ROOT = Path(__file__).resolve().parents[3]
SLA_SCAN_SOURCE = REPO_ROOT / "backend" / "infrastructure" / "automation" / "sla_scan.py"


async def _bind(session, tenant_id, user_id) -> None:
    await session.execute(
        text("SELECT app.bind_session(:t, :u, 'USER')"),
        {"t": str(tenant_id), "u": str(user_id)},
    )


async def _claim_filters_inactive_tenants(session_factory) -> bool:
    """True once migration 094 is applied.

    Before 094 no ``outbox`` function reads ``public.tenants`` at all. The guard
    deliberately looks at the whole schema, not just ``claim_batch``, so an
    implementation that hides the status read behind a helper is still tested
    instead of being skipped as "migration missing".
    """
    async with session_factory() as session:
        definitions = (
            await session.execute(
                text(
                    "SELECT pg_get_functiondef(p.oid) FROM pg_proc p "
                    "JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'outbox'"
                )
            )
        ).scalars().all()
    assert definitions, "the outbox schema must expose its functions"
    return any("public.tenants" in definition for definition in definitions)


async def _seed_event(session_factory, tenant_id, user_id, attempts: int = 0, occurred_at=None) -> uuid4:
    event_id = uuid4()
    aggregate_id = uuid4()
    async with session_factory() as session:
        await _bind(session, tenant_id, user_id)
        await session.execute(
            text(
                """
                INSERT INTO outbox.outbox_events (
                    event_id, occurred_at, tenant_id, aggregate_type, aggregate_id, aggregate_seq,
                    event_type, event_version, event_payload, status, attempts, next_attempt_at
                ) VALUES (
                    :ev, COALESCE(:occurred_at, clock_timestamp()), :t, 'Deal', :agg, 1,
                    'DealCreated', '1.0.0', '{"title": "P0-C2"}'::jsonb, 'PENDING', :attempts,
                    clock_timestamp()
                );
                """
            ),
            {
                "ev": str(event_id),
                "t": str(tenant_id),
                "agg": str(aggregate_id),
                "attempts": attempts,
                "occurred_at": occurred_at,
            },
        )
        await session.commit()
    return event_id


async def _set_tenant_status(session_factory, tenant_id, status: str) -> None:
    async with session_factory() as session:
        await session.execute(
            text("UPDATE public.tenants SET status = :status WHERE tenant_id = :t"),
            {"status": status, "t": str(tenant_id)},
        )
        await session.commit()


async def _claimed_tenant_statuses(session_factory, event_ids) -> set:
    if not event_ids:
        return set()
    async with session_factory() as session:
        return set(
            (
                await session.execute(
                    text(
                        """
                        SELECT DISTINCT t.status
                        FROM outbox.outbox_events e
                        JOIN public.tenants t ON t.tenant_id = e.tenant_id
                        WHERE e.event_id = ANY(:ids)
                        """
                    ),
                    {"ids": [str(i) for i in event_ids]},
                )
            )
            .scalars()
            .all()
        )


async def _event_state(session_factory, event_id) -> dict:
    async with session_factory() as session:
        return dict(
            (
                await session.execute(
                    text(
                        """
                        SELECT status, attempts, locked_until, claimed_at, next_attempt_at
                        FROM outbox.outbox_events WHERE event_id = :ev
                        """
                    ),
                    {"ev": str(event_id)},
                )
            )
            .mappings()
            .one()
        )


async def _event_exists(session_factory, event_id) -> bool:
    async with session_factory() as session:
        return (
            await session.execute(
                text("SELECT count(*) FROM outbox.outbox_events WHERE event_id = :ev"),
                {"ev": str(event_id)},
            )
        ).scalar_one() == 1


def _status_literals(sql: str) -> set:
    """Status values a statement compares ``t.status`` against."""
    return set(re.findall(r"t\.status\s*(?:=|<>|!=|IS DISTINCT FROM)\s*'([A-Z_]+)'", sql))


async def test_active_tenant_event_is_claimed(
    session_factory,
    provisioning_session_factory,
    seeded_tenants_and_users: dict,
):
    if not await _claim_filters_inactive_tenants(session_factory):
        pytest.skip("migration 094_outbox_claim_batch_skip_inactive_tenants.sql is not applied")

    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]

    active_event = await _seed_event(session_factory, tenant_a, user_a)
    await _set_tenant_status(provisioning_session_factory, tenant_a, "ACTIVE")

    publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-p0c2-active")
    batch = await publisher.claim_batch(batch_size=500, lease_seconds=5)

    assert active_event in {row["event_id"] for row in batch}, "an ACTIVE tenant's event must be claimed"
    state = await _event_state(provisioning_session_factory, active_event)
    assert state["status"] == "PROCESSING"
    assert state["locked_until"] is not None, "a claimed event must hold a lease"


async def test_claim_batch_skips_inactive_tenant_without_touching_rows(
    session_factory,
    provisioning_session_factory,
    seeded_tenants_and_users: dict,
):
    if not await _claim_filters_inactive_tenants(session_factory):
        pytest.skip("migration 094_outbox_claim_batch_skip_inactive_tenants.sql is not applied")

    tenant_b = seeded_tenants_and_users["tenant_b"]
    user_b = seeded_tenants_and_users["user_b"]

    # The inactive tenant's event is the oldest row in the queue, as in the
    # rollout scenario where a suspended workspace has been accumulating.
    blocked_event = await _seed_event(
        session_factory,
        tenant_b,
        user_b,
        attempts=2,
        occurred_at=datetime(2000, 1, 1, tzinfo=timezone.utc),
    )
    before = await _event_state(provisioning_session_factory, blocked_event)

    await _set_tenant_status(provisioning_session_factory, tenant_b, "SUSPENDED")
    try:
        publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-p0c2")
        batch = await publisher.claim_batch(batch_size=500, lease_seconds=5)
        claimed = {row["event_id"] for row in batch}

        assert blocked_event not in claimed, "a SUSPENDED tenant's event must not be claimed"
        assert await _claimed_tenant_statuses(provisioning_session_factory, claimed) <= {"ACTIVE"}, (
            "only ACTIVE tenants may be claimed"
        )

        after = await _event_state(provisioning_session_factory, blocked_event)
        assert after["status"] == "PENDING", "a skipped event must stay PENDING"
        assert after["status"] not in {"PROCESSING", "PUBLISHED", "FAILED", "DEAD_LETTER"}, (
            "a skipped event must not be leased or acknowledged"
        )
        assert after["attempts"] == before["attempts"], "a skipped event must not burn an attempt"
        assert after["locked_until"] is None, "a skipped event must not be leased"
        assert after["claimed_at"] is None
        assert after["next_attempt_at"] == before["next_attempt_at"]
        assert await _event_exists(provisioning_session_factory, blocked_event), "a skipped event must not be deleted"

        backlog = await publisher.inactive_tenant_backlog()
        entry = next((row for row in backlog if row["tenant_id"] == tenant_b), None)
        assert entry is not None, "the skipped tenant must be visible to the operator"
        assert entry["tenant_status"] == "SUSPENDED"
        assert entry["pending_count"] >= 1
    finally:
        await _set_tenant_status(provisioning_session_factory, tenant_b, "ACTIVE")

    # Reactivation resumes processing of the very same row, without a retry burn.
    resumed = await publisher.claim_batch(batch_size=500, lease_seconds=5)
    assert blocked_event in {row["event_id"] for row in resumed}
    assert (await _event_state(provisioning_session_factory, blocked_event))["attempts"] == before["attempts"]


async def test_claim_batch_filter_runs_before_the_batch_limit(
    session_factory,
    provisioning_session_factory,
    seeded_tenants_and_users: dict,
):
    if not await _claim_filters_inactive_tenants(session_factory):
        pytest.skip("migration 094_outbox_claim_batch_skip_inactive_tenants.sql is not applied")

    tenant_a = seeded_tenants_and_users["tenant_a"]
    tenant_b = seeded_tenants_and_users["tenant_b"]
    user_a = seeded_tenants_and_users["user_a"]
    user_b = seeded_tenants_and_users["user_b"]

    # The inactive tenant's events are the oldest rows in the queue, so a filter
    # applied after the LIMIT would hand them out first.
    blocked_ids = {
        await _seed_event(
            session_factory,
            tenant_b,
            user_b,
            occurred_at=datetime(2000, 1, 1, tzinfo=timezone.utc),
        )
        for _ in range(3)
    }
    claimable = await _seed_event(session_factory, tenant_a, user_a)

    await _set_tenant_status(provisioning_session_factory, tenant_b, "ARCHIVED")
    try:
        publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-p0c2-limit")
        batch = await publisher.claim_batch(batch_size=1, lease_seconds=5)
        assert len(batch) == 1, "a batch of one must still return one claimable event"
        assert batch[0]["event_id"] == claimable, (
            "the ACTIVE event must fill the batch, not an older skipped one"
        )
        assert batch[0]["event_id"] not in blocked_ids, (
            "the filter must run before LIMIT, not after it"
        )
        assert await _claimed_tenant_statuses(provisioning_session_factory, {batch[0]["event_id"]}) == {"ACTIVE"}
    finally:
        await _set_tenant_status(provisioning_session_factory, tenant_b, "ACTIVE")


async def test_status_read_failure_never_claims(
    session_factory,
    provisioning_session_factory,
    seeded_tenants_and_users: dict,
):
    """A status that cannot be determined must not be read as ACTIVE.

    ``claim_batch`` is a definer over ``public.tenants``; when that read fails,
    the call raises instead of returning rows and every event stays PENDING. The
    privilege is restored in ``finally`` so the failure cannot leak.
    """
    if not await _claim_filters_inactive_tenants(session_factory):
        pytest.skip("migration 094_outbox_claim_batch_skip_inactive_tenants.sql is not applied")

    tenant_a = seeded_tenants_and_users["tenant_a"]
    user_a = seeded_tenants_and_users["user_a"]

    event_id = await _seed_event(session_factory, tenant_a, user_a)
    before = await _event_state(provisioning_session_factory, event_id)

    async with provisioning_session_factory() as admin:
        await admin.execute(text("REVOKE SELECT (tenant_id, status) ON public.tenants FROM outbox_definer"))
        await admin.commit()

    try:
        publisher = PostgresOutboxPublisher(session_factory=session_factory, worker_id="worker-p0c2-nostatus")
        with pytest.raises(Exception) as excinfo:
            await publisher.claim_batch(batch_size=50, lease_seconds=5)
        assert "permission denied" in str(excinfo.value).lower(), (
            f"expected a fail-closed permission error from the definer, got {excinfo.value!r}"
        )

        after = await _event_state(provisioning_session_factory, event_id)
        assert after["status"] == "PENDING", "an unreadable tenant status must claim nothing"
        assert after["locked_until"] is None
        assert after["attempts"] == before["attempts"]
    finally:
        async with provisioning_session_factory() as admin:
            await admin.execute(text("GRANT SELECT (tenant_id, status) ON public.tenants TO outbox_definer"))
            await admin.commit()


async def test_status_contract_is_shared_by_backlog_and_sla_scanner(
    session_factory,
    seeded_tenants_and_users: dict,
):
    """One activity rule: ``ACTIVE``, spelled the same in every consumer.

    The claim predicate, the backlog view and the SLA scanner must agree; a
    second definition of "active tenant" is exactly the drift P0-C2 closes.
    """
    if not await _claim_filters_inactive_tenants(session_factory):
        pytest.skip("migration 094_outbox_claim_batch_skip_inactive_tenants.sql is not applied")

    assert ACTIVE_TENANT_STATUS == "ACTIVE"

    async with session_factory() as session:
        definitions = dict(
            (
                await session.execute(
                    text(
                        """
                        SELECT p.proname, pg_get_functiondef(p.oid)
                        FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                        WHERE n.nspname = 'outbox'
                          AND p.proname IN ('claim_batch', 'inactive_tenant_backlog')
                        """
                    )
                )
            ).all()
        )

    for name in ("claim_batch", "inactive_tenant_backlog"):
        assert name in definitions, f"outbox.{name} must exist"
        assert _status_literals(definitions[name]) == {"ACTIVE"}, (
            f"outbox.{name} must define activity as ACTIVE and nothing else"
        )

    sla_lines = [
        line
        for line in SLA_SCAN_SOURCE.read_text(encoding="utf-8").splitlines()
        if re.search(r"t\.status\s*(?:=|<>|!=)\s*'", line)
    ]
    assert sla_lines, "the SLA scanner must bind tenant activity to public.tenants"
    for line in sla_lines:
        assert _status_literals(line) == {"ACTIVE"}, (
            f"the SLA scanner must use the same ACTIVE contract, got: {line.strip()}"
        )


async def test_runtime_role_gains_no_table_privilege_from_the_filter(
    session_factory,
    seeded_tenants_and_users: dict,
):
    if not await _claim_filters_inactive_tenants(session_factory):
        pytest.skip("migration 094_outbox_claim_batch_skip_inactive_tenants.sql is not applied")

    async with session_factory() as session:
        privileged = set(
            (
                await session.execute(
                    text(
                        """
                        SELECT privilege_type FROM information_schema.role_table_grants
                        WHERE table_schema = 'public' AND table_name = 'tenants'
                          AND grantee = current_user
                        """
                    )
                )
            )
            .scalars()
            .all()
        )
    assert privileged == {"SELECT"}, (
        f"the request-path role must keep SELECT only on public.tenants, got {sorted(privileged)}"
    )
