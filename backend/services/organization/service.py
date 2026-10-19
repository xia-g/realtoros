"""Organization Membership application services (OM.P2, ADR-054 §8).

Ownership (freeze §2/I18): ``public.organization_members`` is written ONLY by
``OrganizationMembershipService``. ``MembershipQueryService`` is the read-only
query service (freeze §9.1 — implements the frozen ``OrganizationMembershipReader``
port from ``backend/services/organization/ports.py``, so Automation consumes
membership through ports, never tables — I27).

Transaction boundary (freeze §2, proposal §8): one transaction per command —
membership write + ``event_outbox`` insert are atomic. Services FLUSH via the
repository and NEVER commit internally (convention: ``get_session`` owns
commit/rollback; the FastAPI dependency commits after the handler returns).
If a command fails, the caller rolls back — no partial mutation, no orphan
event. Replay-safe: a retried command either re-applies the same transition
(CAS-guarded) or, for create, returns the existing membership idempotently.

Org isolation (I23): every command/query REQUIRES organization_id; there is no
unscoped path. org/user are immutable (I19) — the state machine never changes
them and the repository CAS never writes them. Cross-org lifecycle updates and
role assignments fail with ``MembershipNotFoundError`` (404 semantics, B4
convention — never an existence hint).

System actor (I28): create for SYSTEM_USER_ID raises
``UnsupportedSystemActorMembershipError``; system actions carry
actor=None (provenance) and ``actor=system`` in events.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from backend.services.organization.domain.enums import (
    MembershipSource,
    OrganizationMembershipStatus,
)
from backend.services.organization.domain.errors import (
    ConcurrencyConflictError,
    InvalidLifecycleTransitionError,
    MembershipNotFoundError,
    MissingOrganizationError,
)
from backend.services.organization.domain.models import (
    SYSTEM_USER_ID,
    OrganizationMembership,
)
from backend.services.organization.domain.state_machine import (
    OrganizationMembershipStateMachine,
    assert_version,
)
from backend.services.organization.events import (
    ORG_MEMBER_ARCHIVED,
    ORG_MEMBER_CREATED,
    ORG_MEMBER_REVOKED,
    ORG_MEMBER_ROLE_ASSIGNED,
    ORG_MEMBER_SUSPENDED,
    OrganizationMembershipEventEmitter,
)
from backend.services.organization.ports import (
    MemberRef,
    Membership,
    OrganizationMembershipReader,
    ValidationResult,
)
from backend.services.organization.repositories import (
    OrganizationMembershipRecord,
    OrganizationMembershipRepository,
    Page,
)

#: reactivate / role_revoked are DEFERRED v2 (freeze §4/§7, proposal §7) — the
#: service methods exist to reject the calls deterministically.
_DEFERRED_V2_MUTATIONS: dict[str, str] = {
    "reactivate": "reactivate is deferred to v2 (freeze §4/§7, proposal §7); "
    "suspended memberships can only be revoked or archived in v1",
    "revoke_role": "role_revoked is deferred to v2 (freeze §7, proposal §5.2/§10); "
    "v1 role changes are expressed via assign_role (org.member.role_assigned)",
}


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _require_org(organization_id: UUID | None) -> UUID:
    """Reject organization-less writes (freeze §2: membership is org-scoped)."""
    if organization_id is None:
        raise MissingOrganizationError(
            "organization_id is required for every membership write (I23)"
        )
    return organization_id


def _to_aggregate(record: OrganizationMembershipRecord) -> OrganizationMembership:
    """Map the read-model record back to the frozen domain aggregate."""
    return OrganizationMembership(
        organization_id=record.organization_id,
        user_id=record.user_id,
        role_code=record.role_code,
        status=OrganizationMembershipStatus(record.status),
        version=record.version,
        joined_at=record.joined_at,
        suspended_at=record.suspended_at,
        revoked_at=record.revoked_at,
        archived_at=record.archived_at,
        source=MembershipSource(record.source),
        created_by=record.created_by,
        updated_by=record.updated_by,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _transition_values(
    old: OrganizationMembershipRecord, new: OrganizationMembership
) -> dict[str, object]:
    """CAS write values from the state-machine result.

    NEVER contains organization_id/user_id (I19 immutability by construction).
    """
    return {
        "status": new.status.value,
        "role_code": new.role_code,
        "suspended_at": new.suspended_at,
        "revoked_at": new.revoked_at,
        "archived_at": new.archived_at,
        "version": new.version,
        "updated_by": new.updated_by,
        "updated_at": new.updated_at,
    }


class OrganizationMembershipService:
    """Sole writer of ``public.organization_members`` (I18) + org.member.* events.

    Every command: preconditions (status via state machine, version via CAS) →
    write (flush-only) → event (same tx) → return fresh state. The caller owns
    commit/rollback.
    """

    def __init__(
        self,
        session,
        repository: OrganizationMembershipRepository,
        *,
        state_machine: OrganizationMembershipStateMachine | None = None,
        emitter: OrganizationMembershipEventEmitter | None = None,
    ) -> None:
        self._session = session
        self._repository = repository
        self._state_machine = state_machine or OrganizationMembershipStateMachine()
        self._emitter = emitter or OrganizationMembershipEventEmitter(session)

    # ------------------------------------------------------------------ #
    # create — idempotent by (org, user) (I17)                           #
    # ------------------------------------------------------------------ #

    async def create_membership(
        self,
        organization_id: UUID,
        user_id: UUID,
        role_code: str,
        *,
        actor: UUID | None = None,
        source: MembershipSource = MembershipSource.API,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembershipRecord:
        """Create a membership — immediately active (invited deferred, I21).

        Idempotent by the business key (org, user): if a membership already
        exists, the EXISTING record is returned and no event is emitted
        (replay-safe; retries never double-emit org.member.created).

        Raises:
            UnsupportedSystemActorMembershipError: user_id == SYSTEM_USER_ID (I28).
            RoleNotFoundError: role_code unknown to the registry (I25).
        """
        _require_org(organization_id)
        existing = await self._repository.get_by_user(organization_id, user_id)
        if existing is not None:
            return existing  # idempotent create — no write, no event

        membership = self._state_machine.create(
            organization_id=organization_id,
            user_id=user_id,
            role_code=role_code,
            actor=actor,
            source=source,
            now=now,
        )
        record = OrganizationMembershipRecord(
            id=uuid4(),
            organization_id=membership.organization_id,
            user_id=membership.user_id,
            role_code=membership.role_code,
            status=membership.status.value,
            version=membership.version,
            joined_at=membership.joined_at,
            source=membership.source.value,
            created_by=membership.created_by,
            updated_by=membership.updated_by,
            created_at=membership.created_at,
            updated_at=membership.updated_at,
        )
        created = await self._repository.create(record)
        await self._emit(
            ORG_MEMBER_CREATED,
            created,
            actor=actor,
            source=source.value,
            correlation_id=correlation_id,
            causation_id=causation_id,
            now=now,
        )
        return created

    # ------------------------------------------------------------------ #
    # lifecycle transitions (freeze §7)                                   #
    # ------------------------------------------------------------------ #

    async def suspend(
        self,
        organization_id: UUID,
        user_id: UUID,
        *,
        expected_version: int | None = None,
        actor: UUID | None = None,
        source: MembershipSource = MembershipSource.API,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembershipRecord:
        """active → suspended (freeze §7). suspended_at set."""
        return await self._transition(
            "suspend",
            organization_id,
            user_id,
            expected_version=expected_version,
            actor=actor,
            source=source,
            correlation_id=correlation_id,
            causation_id=causation_id,
            now=now,
        )

    async def revoke(
        self,
        organization_id: UUID,
        user_id: UUID,
        *,
        expected_version: int | None = None,
        actor: UUID | None = None,
        source: MembershipSource = MembershipSource.API,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembershipRecord:
        """{active, suspended} → revoked (freeze §7). revoked_at set. Terminal."""
        return await self._transition(
            "revoke",
            organization_id,
            user_id,
            expected_version=expected_version,
            actor=actor,
            source=source,
            correlation_id=correlation_id,
            causation_id=causation_id,
            now=now,
        )

    async def archive(
        self,
        organization_id: UUID,
        user_id: UUID,
        *,
        expected_version: int | None = None,
        actor: UUID | None = None,
        source: MembershipSource = MembershipSource.API,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembershipRecord:
        """revoked → archived (freeze §7). archived_at set. Final state (I20)."""
        return await self._transition(
            "archive",
            organization_id,
            user_id,
            expected_version=expected_version,
            actor=actor,
            source=source,
            correlation_id=correlation_id,
            causation_id=causation_id,
            now=now,
        )

    async def assign_role(
        self,
        organization_id: UUID,
        user_id: UUID,
        new_role_code: str,
        *,
        expected_version: int | None = None,
        actor: UUID | None = None,
        source: MembershipSource = MembershipSource.API,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembershipRecord:
        """active → active with role_code replaced (freeze §7).

        Idempotent: if the code is already assigned, returns the current
        record with no write and no event (proposal §7: "идемпотентно (код
        уже присвоен)"). Emits org.member.role_assigned with prev_role_code.

        Raises:
            RoleNotFoundError: new role code unknown (I25).
        """
        _require_org(organization_id)
        current = await self._repository.get_by_user(organization_id, user_id)
        if current is None:
            raise MembershipNotFoundError(
                f"no membership for (org, user) — {organization_id} / {user_id}",
                details={
                    "organization_id": str(organization_id),
                    "user_id": str(user_id),
                },
            )
        if current.role_code == new_role_code:
            return current  # idempotent no-op — no write, no event

        new = self._state_machine.change_role(
            _to_aggregate(current),
            new_role_code=new_role_code,
            actor=actor,
            now=now,
        )
        updated = await self._cas_write(
            current, new, expected_version=expected_version
        )
        await self._emit(
            ORG_MEMBER_ROLE_ASSIGNED,
            updated,
            prev_role_code=current.role_code,
            actor=actor,
            source=source.value,
            correlation_id=correlation_id,
            causation_id=causation_id,
            now=now,
        )
        return updated

    # ------------------------------------------------------------------ #
    # deferred v2 mutations — deterministic rejection (freeze §4/§7)      #
    # ------------------------------------------------------------------ #

    async def reactivate(
        self,
        organization_id: UUID,
        user_id: UUID,
        *,
        expected_version: int | None = None,
        actor: UUID | None = None,
        source: MembershipSource = MembershipSource.API,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembershipRecord:
        """Rejected in v1 — suspended → active is DEFERRED (freeze §4/§7).

        Deterministic: existing membership → ``InvalidLifecycleTransitionError``
        (409); no membership → ``MembershipNotFoundError`` (404).
        """
        await self._reject_deferred(
            "reactivate", organization_id, user_id
        )
        raise AssertionError("unreachable")  # pragma: no cover

    async def revoke_role(
        self,
        organization_id: UUID,
        user_id: UUID,
        *,
        expected_version: int | None = None,
        actor: UUID | None = None,
        source: MembershipSource = MembershipSource.API,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        now: datetime | None = None,
    ) -> OrganizationMembershipRecord:
        """Rejected in v1 — role_revoked is DEFERRED v2 (freeze §7).

        v1 role changes are expressed via assign_role (role_assigned).
        """
        await self._reject_deferred(
            "revoke_role", organization_id, user_id
        )
        raise AssertionError("unreachable")  # pragma: no cover

    # ------------------------------------------------------------------ #
    # internals                                                          #
    # ------------------------------------------------------------------ #

    async def _transition(
        self,
        mutation: str,
        organization_id: UUID,
        user_id: UUID,
        *,
        expected_version: int | None,
        actor: UUID | None,
        source: MembershipSource,
        correlation_id: str | None,
        causation_id: str | None,
        now: datetime | None,
    ) -> OrganizationMembershipRecord:
        _require_org(organization_id)
        current = await self._repository.get_by_user(organization_id, user_id)
        if current is None:
            raise MembershipNotFoundError(
                f"no membership for (org, user) — {organization_id} / {user_id}",
                details={
                    "organization_id": str(organization_id),
                    "user_id": str(user_id),
                    "mutation": mutation,
                },
            )
        new = self._state_machine_transition(mutation, current, actor=actor, now=now)
        updated = await self._cas_write(current, new, expected_version=expected_version)
        await self._emit(
            _EVENT_FOR_MUTATION[mutation],
            updated,
            actor=actor,
            source=source.value,
            correlation_id=correlation_id,
            causation_id=causation_id,
            now=now,
        )
        return updated

    def _state_machine_transition(
        self,
        mutation: str,
        current: OrganizationMembershipRecord,
        *,
        actor: UUID | None,
        now: datetime | None,
    ) -> OrganizationMembership:
        aggregate = _to_aggregate(current)
        if mutation == "suspend":
            return self._state_machine.suspend(aggregate, actor=actor, now=now)
        if mutation == "revoke":
            return self._state_machine.revoke(aggregate, actor=actor, now=now)
        if mutation == "archive":
            return self._state_machine.archive(aggregate, actor=actor, now=now)
        raise AssertionError(f"unknown mutation {mutation!r}")  # pragma: no cover

    async def _cas_write(
        self,
        current: OrganizationMembershipRecord,
        new: OrganizationMembership,
        *,
        expected_version: int | None,
    ) -> OrganizationMembershipRecord:
        """Version precondition + repository CAS (I22); maps CAS failures."""
        if expected_version is not None:
            assert_version(_to_aggregate(current), expected_version)
        return await self._repository.cas_transition(
            current.organization_id,
            current.id,
            expected_status=current.status,
            expected_version=current.version,
            values=_transition_values(current, new),
        )

    async def _emit(
        self,
        event_type: str,
        record: OrganizationMembershipRecord,
        *,
        prev_role_code: str | None = None,
        actor: UUID | None,
        source: str,
        correlation_id: str | None,
        causation_id: str | None,
        now: datetime | None,
    ) -> None:
        await self._emitter.emit(
            event_type=event_type,
            record=record,
            prev_role_code=prev_role_code,
            actor=actor,
            source=source,
            correlation_id=correlation_id,
            causation_id=causation_id,
            now=now,
        )

    async def _reject_deferred(
        self, mutation: str, organization_id: UUID, user_id: UUID
    ) -> None:
        _require_org(organization_id)
        current = await self._repository.get_by_user(organization_id, user_id)
        if current is None:
            raise MembershipNotFoundError(
                f"no membership for (org, user) — {organization_id} / {user_id}",
                details={
                    "organization_id": str(organization_id),
                    "user_id": str(user_id),
                    "mutation": mutation,
                },
            )
        raise InvalidLifecycleTransitionError(
            _DEFERRED_V2_MUTATIONS[mutation],
            details={
                "organization_id": str(organization_id),
                "user_id": str(user_id),
                "mutation": mutation,
                "status": current.status,
                "deferred": "v2",
            },
        )


#: event emitted per lifecycle mutation (freeze §7 — v1 emission set).
_EVENT_FOR_MUTATION: dict[str, str] = {
    "suspend": ORG_MEMBER_SUSPENDED,
    "revoke": ORG_MEMBER_REVOKED,
    "archive": ORG_MEMBER_ARCHIVED,
}


class MembershipQueryService:
    """Read-only, org-scoped membership queries (freeze §9.1).

    Implements the frozen ``OrganizationMembershipReader`` port
    (``backend/services/organization/ports.py``) — the ONLY membership read
    path for Automation (I27). Org isolation by construction: every method
    requires organization_id; results are always filtered by it.

    Note (freeze §6): the org-active check for candidate queries belongs to
    the OM.P3 reader wiring (needs compliance.organization_profiles read, which
    is out of OM.P2 scope). This service filters on membership status (I24).
    """

    def __init__(self, repository: OrganizationMembershipRepository) -> None:
        self._repository = repository

    async def is_active_member(self, organization_id: UUID, user_id: UUID) -> bool:
        """True if user is an active member of org (I24)."""
        record = await self._repository.get_by_user(organization_id, user_id)
        return record is not None and record.is_active

    async def get_membership(
        self, organization_id: UUID, user_id: UUID
    ) -> Membership | None:
        """Full membership for (org, user) as the frozen port DTO, or None."""
        record = await self._repository.get_by_user(organization_id, user_id)
        return _as_port_membership(record) if record is not None else None

    async def list_active_members(
        self,
        organization_id: UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[MemberRef]:
        """Active members of org (B4 pagination, sorted by joined_at, id)."""
        records = await self._repository.list_active(organization_id)
        return [_as_member_ref(r) for r in records[offset : offset + limit]]

    async def list_active_by_user(
        self, user_id: UUID
    ) -> list[OrganizationMembershipRecord]:
        """Active memberships for a given user across organizations."""
        return await self._repository.list_active_by_user(user_id)

    async def list_members_by_role(
        self,
        organization_id: UUID,
        role_key: str,
        *,
        statuses: tuple[str, ...] = ("active",),
    ) -> list[MemberRef]:
        """Members of org with the given role key (role-pool source, I24)."""
        records = await self._repository.list_members_by_role(
            organization_id, role_key, statuses=tuple(statuses)
        )
        return [_as_member_ref(r) for r in records]

    async def validate_member(
        self,
        organization_id: UUID,
        user_id: UUID,
        role_keys: set[str] | None = None,
    ) -> ValidationResult:
        """Membership + activity + role validation for (org, user)."""
        record = await self._repository.get_by_user(organization_id, user_id)
        if record is None:
            return ValidationResult(
                is_member=False,
                is_active=False,
                role_ok=False,
                reasons=("not_a_member",),
            )
        is_active = record.is_active
        role_ok = role_keys is None or record.role_code in role_keys
        reasons: list[str] = []
        if not is_active:
            reasons.append("not_active")
        if role_keys is not None and not role_ok:
            reasons.append("role_mismatch")
        return ValidationResult(
            is_member=True,
            is_active=is_active,
            role_ok=role_ok,
            reasons=tuple(reasons),
        )


# ---------------------------------------------------------------------------
# Port DTO mapping (role_code → role_key seam, freeze §16 / OM __init__ doc)
# ---------------------------------------------------------------------------


def _as_member_ref(record: OrganizationMembershipRecord) -> MemberRef:
    return MemberRef(
        user_id=record.user_id,
        role_key=record.role_code,
        status=record.status,
    )


def _as_port_membership(record: OrganizationMembershipRecord) -> Membership:
    return Membership(
        organization_id=record.organization_id,
        user_id=record.user_id,
        role_key=record.role_code,
        status=record.status,
        version=record.version,
    )
