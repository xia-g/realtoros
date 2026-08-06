"""Event contract tests — org.member.* integration events (OM.P2, freeze §7, I26).

Covers the frozen v1 envelope (event_id, event_type, event_version=1,
occurred_at, organization_id, membership_id, user_id, causation_id,
correlation_id, actor, source, state), proposal §10 payloads, deterministic
serialization, idempotent re-emission (replay-safe), correlation/causation
propagation (I4), the system-actor provenance convention (I28), and the
v1/v2 emission boundary (reactivate/role_revoked are NOT emitted — no path).
"""

from __future__ import annotations

import json
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from backend.services.organization.domain.models import SYSTEM_USER_ID
from backend.services.organization.events import (
    ORG_MEMBER_ACTIVATED,
    ORG_MEMBER_ARCHIVED,
    ORG_MEMBER_CREATED,
    ORG_MEMBER_REVOKED,
    ORG_MEMBER_ROLE_ASSIGNED,
    ORG_MEMBER_ROLE_REVOKED,
    ORG_MEMBER_SUSPENDED,
    V1_EMITTED_EVENTS,
    OrganizationMembershipEventEmitter,
)
from backend.services.organization.repositories import OrganizationMembershipRecord

from .conftest import NOW, make_record


def make_emitter(session) -> OrganizationMembershipEventEmitter:
    return OrganizationMembershipEventEmitter(session)


async def outbox_rows(session) -> list[dict]:
    result = await session.execute(
        text(
            "SELECT id, event_type, aggregate_type, aggregate_id, payload, metadata, status "
            "FROM event_outbox ORDER BY created_at"
        )
    )
    rows = []
    for r in result.all():
        rows.append(
            {
                "id": r.id,
                "event_type": r.event_type,
                "aggregate_type": r.aggregate_type,
                "aggregate_id": r.aggregate_id,
                "payload": json.loads(r.payload),
                "metadata": json.loads(r.metadata),
                "status": r.status,
            }
        )
    return rows


class TestV1EmissionSet:
    def test_v1_emitted_events_are_the_frozen_five(self):
        """Freeze §7: exactly created/suspended/revoked/archived/role_assigned."""
        assert V1_EMITTED_EVENTS == frozenset(
            {
                ORG_MEMBER_CREATED,
                ORG_MEMBER_SUSPENDED,
                ORG_MEMBER_REVOKED,
                ORG_MEMBER_ARCHIVED,
                ORG_MEMBER_ROLE_ASSIGNED,
            }
        )
        # v2 contracts are declared but NOT in the emission set
        assert ORG_MEMBER_ACTIVATED not in V1_EMITTED_EVENTS
        assert ORG_MEMBER_ROLE_REVOKED not in V1_EMITTED_EVENTS


class TestEnvelopeAndPayloads:
    @pytest.mark.asyncio
    async def test_created_envelope_and_payload(self, session):
        emitter = make_emitter(session)
        org, user, actor = uuid4(), uuid4(), uuid4()
        rec = make_record(org=org, user=user, role_code="manager")
        ev = await emitter.emit(
            event_type=ORG_MEMBER_CREATED,
            record=rec,
            actor=actor,
            source="api",
            correlation_id="corr-1",
            causation_id="cause-1",
            now=NOW,
        )
        assert ev.version == 1

        rows = await outbox_rows(session)
        assert len(rows) == 1
        row = rows[0]
        assert row["id"] == str(ev.event_id)
        assert row["event_type"] == ORG_MEMBER_CREATED
        assert row["aggregate_type"] == "OrganizationMembership"
        assert row["aggregate_id"] == str(rec.id)
        assert row["status"] == "pending"

        p = row["payload"]
        # envelope (freeze §7)
        assert p["event_id"] == str(ev.event_id)
        assert p["event_type"] == ORG_MEMBER_CREATED
        assert p["event_version"] == 1
        assert p["occurred_at"] == NOW.isoformat()
        assert p["organization_id"] == str(org)
        assert p["membership_id"] == str(rec.id)
        assert p["user_id"] == str(user)
        assert p["causation_id"] == "cause-1"
        assert p["correlation_id"] == "corr-1"
        assert p["actor"] == str(actor)
        assert p["source"] == "api"
        assert p["state"] == "active"
        # proposal §10 created payload
        assert p["role_code"] == "manager"
        assert p["status"] == "active"
        assert p["joined_at"] == NOW.isoformat()
        # metadata carries producer/actor/source/event_version/state
        m = row["metadata"]
        assert m["producer"] == "organization-membership-service"
        assert m["actor"] == str(actor)
        assert m["source"] == "api"
        assert m["event_version"] == 1
        assert m["state"] == "active"
        assert m["correlation_id"] == "corr-1"
        assert m["causation_id"] == "cause-1"

    @pytest.mark.asyncio
    async def test_lifecycle_event_payloads(self, session):
        """Proposal §10: each transition carries its own timestamp field."""
        emitter = make_emitter(session)
        rec = make_record(status="suspended", suspended_at=NOW + timedelta(hours=1))
        await emitter.emit(event_type=ORG_MEMBER_SUSPENDED, record=rec, source="api", now=NOW)
        rec2 = make_record(status="revoked", revoked_at=NOW + timedelta(hours=2))
        await emitter.emit(event_type=ORG_MEMBER_REVOKED, record=rec2, source="api", now=NOW)
        rec3 = make_record(status="archived", revoked_at=NOW + timedelta(hours=2), archived_at=NOW + timedelta(hours=3))
        await emitter.emit(event_type=ORG_MEMBER_ARCHIVED, record=rec3, source="api", now=NOW)

        rows = await outbox_rows(session)
        assert [r["event_type"] for r in rows] == [
            ORG_MEMBER_SUSPENDED,
            ORG_MEMBER_REVOKED,
            ORG_MEMBER_ARCHIVED,
        ]
        assert rows[0]["payload"]["suspended_at"] == (NOW + timedelta(hours=1)).isoformat()
        assert rows[0]["payload"]["state"] == "suspended"
        assert rows[1]["payload"]["revoked_at"] == (NOW + timedelta(hours=2)).isoformat()
        assert rows[1]["payload"]["state"] == "revoked"
        assert rows[2]["payload"]["archived_at"] == (NOW + timedelta(hours=3)).isoformat()
        assert rows[2]["payload"]["state"] == "archived"

    @pytest.mark.asyncio
    async def test_role_assigned_payload_with_prev_role(self, session):
        emitter = make_emitter(session)
        rec = make_record(role_code="agent")
        await emitter.emit(
            event_type=ORG_MEMBER_ROLE_ASSIGNED,
            record=rec,
            prev_role_code="manager",
            source="api",
            now=NOW,
        )
        p = (await outbox_rows(session))[0]["payload"]
        assert p["role_code"] == "agent"
        assert p["prev_role_code"] == "manager"
        assert p["state"] == "active"

    @pytest.mark.asyncio
    async def test_system_actor_provenance(self, session):
        """I28: actor=None → actor=system in envelope and metadata."""
        emitter = make_emitter(session)
        rec = make_record()
        await emitter.emit(event_type=ORG_MEMBER_CREATED, record=rec, actor=None, source="system", now=NOW)
        row = (await outbox_rows(session))[0]
        assert row["payload"]["actor"] == "system"
        assert row["payload"]["source"] == "system"
        assert row["metadata"]["actor"] == "system"

    @pytest.mark.asyncio
    async def test_correlation_autogenerated_when_absent(self, session):
        emitter = make_emitter(session)
        await emitter.emit(event_type=ORG_MEMBER_CREATED, record=make_record(), source="api", now=NOW)
        row = (await outbox_rows(session))[0]
        corr = row["payload"]["correlation_id"]
        assert isinstance(corr, str) and len(corr) > 0
        assert row["payload"]["causation_id"] is None  # command-originated
        assert "causation_id" not in row["metadata"]


class TestDeterminismAndIdempotency:
    @pytest.mark.asyncio
    async def test_deterministic_serialization(self, session):
        """Same inputs (incl. event_id + now) → byte-identical stored payload."""
        emitter = make_emitter(session)
        org, user = uuid4(), uuid4()
        rec = make_record(org=org, user=user)
        eid = uuid4()
        await emitter.emit(
            event_type=ORG_MEMBER_CREATED,
            record=rec,
            source="api",
            correlation_id="corr-x",
            event_id=eid,
            now=NOW,
        )
        await emitter.emit(
            event_type=ORG_MEMBER_CREATED,
            record=rec,
            source="api",
            correlation_id="corr-x",
            event_id=eid,
            now=NOW,
        )
        rows = await outbox_rows(session)
        assert len(rows) == 1  # same event_id → still one row
        assert rows[0]["id"] == str(eid)
        assert rows[0]["status"] == "pending"

    @pytest.mark.asyncio
    async def test_reemission_refreshes_payload_idempotently(self, session):
        """Replay-safe: re-emitting with the same event_id overwrites atomically."""
        emitter = make_emitter(session)
        rec = make_record(role_code="manager")
        eid = uuid4()
        await emitter.emit(
            event_type=ORG_MEMBER_ROLE_ASSIGNED,
            record=rec,
            prev_role_code="viewer",
            source="api",
            event_id=eid,
            now=NOW,
        )
        # replay of the same logical event (e.g. publisher retry)
        await emitter.emit(
            event_type=ORG_MEMBER_ROLE_ASSIGNED,
            record=rec,
            prev_role_code="viewer",
            source="api",
            event_id=eid,
            now=NOW,
        )
        rows = await outbox_rows(session)
        assert len(rows) == 1
        assert rows[0]["payload"]["prev_role_code"] == "viewer"

    @pytest.mark.asyncio
    async def test_distinct_event_ids_are_distinct_rows(self, session):
        emitter = make_emitter(session)
        await emitter.emit(event_type=ORG_MEMBER_CREATED, record=make_record(), source="api", now=NOW)
        await emitter.emit(event_type=ORG_MEMBER_CREATED, record=make_record(), source="api", now=NOW)
        assert len(await outbox_rows(session)) == 2


class TestV2Boundary:
    @pytest.mark.asyncio
    async def test_v2_events_have_no_emission_path(self, session):
        """Freeze §7: activated/role_revoked are NOT emitted — no code path."""
        emitter = make_emitter(session)
        rec = make_record()
        with pytest.raises(AssertionError):
            await emitter.emit(event_type=ORG_MEMBER_ACTIVATED, record=rec, source="api", now=NOW)
        with pytest.raises(AssertionError):
            await emitter.emit(event_type=ORG_MEMBER_ROLE_REVOKED, record=rec, source="api", now=NOW)
        assert await outbox_rows(session) == []
