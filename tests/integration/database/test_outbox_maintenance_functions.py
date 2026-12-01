"""Targeted regression: outbox partition maintenance after migrations 091 + 092.

Antigravity review remark 3 — ``fn_ensure_partitions`` / ``fn_retire_*`` were
not measured after ``091_outbox_definer_failure_path.sql`` changed the owners
of ``outbox.claim_batch`` / ``outbox.mark_published`` to ``outbox_definer``.
This test measures them on the current schema: creation, idempotency, refusal
on a missing partition, relocation + maintenance log, retention sweep, and the
ownership split (only the two claim/mark functions move to the definer role).

DEF-P06F-OUTBOX-MAINT-001 (variant B, Owner decision of 2026-11-30):
``canonical_schema_bootstrap.sql`` defined ``outbox.partition_maintenance_log``
with ``performed_at`` / ``performed_by`` and a NOT NULL ``row_count`` and no
``target_schema``, while ``fn_retire_partition`` inserts
``target_schema, executed_at, executed_by`` and no ``row_count`` — and writes
``action = 'DETACH_AND_RELOCATE'``, which the old CHECK constraint rejected.
Migration ``092_partition_maintenance_log_v2.sql`` brings the table to the
shape the function already writes; the function itself is unchanged. The two
retire tests below assert the exact logged values.

Runs in a privileged session: the functions are SECURITY DEFINER, so the
assertions are about the functions themselves, not about row visibility.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession


# Monthly partitions the canonical bootstrap creates; a test run must not
# remove them, whatever its before/after snapshot says.
_BOOTSTRAP_PARTITIONS = {
    "outbox_events_y2026m11",
    "outbox_events_y2026m12",
    "outbox_events_y2027m01",
    "outbox_events_y2027m02",
}


async def _outbox_partition_names(session: AsyncSession) -> set[str]:
    rows = await session.execute(
        text(
            "SELECT c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "JOIN pg_inherits i ON i.inhrelid = c.oid "
            "JOIN pg_class p ON p.oid = i.inhparent "
            "WHERE n.nspname = 'outbox' AND p.relname = 'outbox_events'"
        )
    )
    return {r[0] for r in rows}


async def _archive_names(session: AsyncSession) -> set[str]:
    rows = await session.execute(
        text(
            "SELECT c.relname FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'outbox_archive'"
        )
    )
    return {r[0] for r in rows}


async def _maintenance_log_rows(
    session: AsyncSession, partition_name: str
) -> list[dict]:
    rows = await session.execute(
        text(
            "SELECT action, target_schema, row_count, archive_object, detail, "
            "executed_at, executed_by, performed_at, performed_by "
            "FROM outbox.partition_maintenance_log "
            "WHERE partition_name = :name ORDER BY log_id"
        ),
        {"name": partition_name},
    )
    return [dict(r._mapping) for r in rows]


@pytest.mark.asyncio
async def test_ensure_partitions_creates_and_is_idempotent(
    privileged_session_factory,
):
    async with privileged_session_factory() as session:
        # Creating a monthly partition fails while the default partition holds
        # rows of that month, so the measurement starts from an empty outbox.
        await session.execute(text("DELETE FROM outbox.outbox_events"))
        await session.commit()

        before = await _outbox_partition_names(session)
        try:
            first = (
                await session.execute(text("SELECT outbox.fn_ensure_partitions(2)"))
            ).scalar_one()
            await session.commit()

            second = (
                await session.execute(text("SELECT outbox.fn_ensure_partitions(2)"))
            ).scalar_one()
            await session.commit()

            names = await _outbox_partition_names(session)
        finally:
            await session.rollback()
            created = (await _outbox_partition_names(session)) - before
            for name in sorted(created):
                # Never drop the bootstrap-window partitions the canonical DDL
                # creates; only what this run added.
                if name in _BOOTSTRAP_PARTITIONS:
                    continue
                await session.execute(text(f"DROP TABLE IF EXISTS outbox.{name}"))
            await session.commit()

    assert first >= 0
    assert second == 0, "second sweep must create nothing"
    assert len(names) >= 3, f"expected current month + 2 ahead, got {sorted(names)}"


@pytest.mark.asyncio
async def test_retire_partition_moves_and_logs(privileged_session_factory):
    async with privileged_session_factory() as session:
        # fn_retire_partition is SECURITY DEFINER, so current_user inside the
        # body is the function owner, not the calling session user.
        definer = (
            await session.execute(
                text(
                    "SELECT pg_get_userbyid(p.proowner) FROM pg_proc p "
                    "JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'outbox' AND p.proname = 'fn_retire_partition'"
                )
            )
        ).scalar_one()

        await session.execute(
            text(
                "CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2000m01 "
                "PARTITION OF outbox.outbox_events "
                "FOR VALUES FROM ('2000-01-01 00:00:00+00') TO ('2000-02-01 00:00:00+00')"
            )
        )
        await session.commit()

        try:
            await session.execute(
                text("SELECT outbox.fn_retire_partition('outbox_events_y2000m01', 'public')")
            )
            await session.commit()

            relocated = (
                await session.execute(
                    text(
                        "SELECT to_regclass('public.outbox_events_y2000m01') IS NOT NULL"
                    )
                )
            ).scalar_one()
            rows = await _maintenance_log_rows(session, "outbox_events_y2000m01")

            # A second retire of the same name must fail closed and add no row.
            with pytest.raises(DBAPIError) as exc:
                await session.execute(
                    text(
                        "SELECT outbox.fn_retire_partition('outbox_events_y2000m01', 'public')"
                    )
                )
            await session.rollback()
            rows_after_retry = await _maintenance_log_rows(session, "outbox_events_y2000m01")
        finally:
            await session.rollback()
            await session.execute(
                text("DROP TABLE IF EXISTS public.outbox_events_y2000m01")
            )
            await session.execute(
                text("DROP TABLE IF EXISTS outbox.outbox_events_y2000m01")
            )
            await session.execute(
                text(
                    "DELETE FROM outbox.partition_maintenance_log "
                    "WHERE partition_name = 'outbox_events_y2000m01'"
                )
            )
            await session.commit()

    assert relocated is True
    assert getattr(exc.value.orig, "sqlstate", None) == "P0002"

    assert len(rows) == 1, f"exactly one log row per retire, got {rows}"
    entry = rows[0]
    assert entry["action"] == "DETACH_AND_RELOCATE"
    assert entry["target_schema"] == "public"
    assert entry["row_count"] is None
    assert entry["archive_object"] is None
    assert entry["detail"] is None
    assert entry["executed_at"] is not None
    assert entry["executed_by"] == definer, "audit records the definer, not the caller"
    assert entry["performed_at"] is not None
    assert entry["performed_by"] == definer, "performed_by comes from the same definer session"
    assert len(rows_after_retry) == 1, "repeat retire must not duplicate the log row"


@pytest.mark.asyncio
async def test_retire_missing_partition_fails_closed(privileged_session_factory):
    async with privileged_session_factory() as session:
        with pytest.raises(DBAPIError) as exc:
            await session.execute(
                text("SELECT outbox.fn_retire_partition('outbox_events_y1999m12', 'public')")
            )
        await session.rollback()

    assert getattr(exc.value.orig, "sqlstate", None) == "P0002"


@pytest.mark.asyncio
async def test_retire_old_partitions_sweeps_expired_only(privileged_session_factory):
    async with privileged_session_factory() as session:
        await session.execute(text("CREATE SCHEMA IF NOT EXISTS outbox_archive"))
        await session.execute(
            text(
                "CREATE TABLE IF NOT EXISTS outbox.outbox_events_y2000m02 "
                "PARTITION OF outbox.outbox_events "
                "FOR VALUES FROM ('2000-02-01 00:00:00+00') TO ('2000-03-01 00:00:00+00')"
            )
        )
        await session.commit()

        # The sweep retires every expired partition, so it is not naturally
        # isolated: remember what already sat in the archive and drop only what
        # this call created.
        before = await _archive_names(session)
        created: set[str] = set()
        restored: set[str] = set()

        try:
            retired = (
                await session.execute(text("SELECT outbox.fn_retire_old_partitions(6)"))
            ).scalar_one()
            # Stay inside the transaction: DETACH and the archive CREATE TABLE
            # are transactional, so a rollback in finally puts every partition
            # the sweep moved back where it was (the sweep retires whole
            # calendar years, so committing here would damage the shared DB).
            await session.flush()

            after = await _archive_names(session)
            created = after - before

            names = await _outbox_partition_names(session)
            archived = (
                await session.execute(
                    text(
                        "SELECT to_regclass('outbox_archive.outbox_events_y2000m02') IS NOT NULL"
                    )
                )
            ).scalar_one()
            rows = await _maintenance_log_rows(session, "outbox_events_y2000m02")
        finally:
            await session.rollback()
            restored = await _outbox_partition_names(session)
            leftover = (await _archive_names(session)) - before
            for name in sorted(leftover):
                await session.execute(
                    text(f"DROP TABLE IF EXISTS outbox_archive.{name}")
                )
            await session.execute(
                text("DROP TABLE IF EXISTS outbox_archive.outbox_events_y2000m02")
            )
            await session.execute(
                text("DROP TABLE IF EXISTS outbox.outbox_events_y2000m02")
            )
            await session.execute(
                text(
                    "DELETE FROM outbox.partition_maintenance_log "
                    "WHERE partition_name = 'outbox_events_y2000m02'"
                )
            )
            await session.commit()

    assert _BOOTSTRAP_PARTITIONS <= restored, (
        "the sweep must not damage bootstrap partitions: "
        f"missing {sorted(_BOOTSTRAP_PARTITIONS - restored)}"
    )

    assert retired >= 1
    assert "outbox_events_y2000m02" not in names
    assert archived is True
    assert len(rows) == 1, f"fn_retire_old_partitions delegates once, got {rows}"
    assert rows[0]["action"] == "DETACH_AND_RELOCATE"
    assert rows[0]["target_schema"] == "outbox_archive"


@pytest.mark.asyncio
async def test_only_claim_and_mark_are_owned_by_outbox_definer(
    privileged_session_factory,
):
    """091 must not touch the maintenance functions' ownership."""
    async with privileged_session_factory() as session:
        rows = await session.execute(
            text(
                "SELECT p.proname, pg_get_userbyid(p.proowner) AS owner "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                "WHERE n.nspname = 'outbox' "
                "AND p.proname IN ('claim_batch', 'mark_published', 'mark_failed', "
                "'fn_ensure_partitions', 'fn_retire_partition', 'fn_retire_old_partitions')"
            )
        )
        owners = {name: owner for name, owner in rows}

    assert owners["fn_ensure_partitions"] != "outbox_definer"
    assert owners["fn_retire_partition"] != "outbox_definer"
    assert owners["fn_retire_old_partitions"] != "outbox_definer"
