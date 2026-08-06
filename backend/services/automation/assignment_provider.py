"""AssignmentCandidateProvider — B5-owned candidate resolution (plan §2, variant C v1).

Composes ONLY the frozen read ports (I27/I24): ``OrganizationMembershipReader``,
``RolePoolResolver`` (both canonical in ``backend/services/organization/ports.py``,
re-exported by automation ports) and the B5-owned ``DealGateway``. It has NO
access to membership/automation persistence, NO session, NO repositories — it is
a pure resolution component inside the assignment transaction.

Resolution chain (plan §2 variant C, deterministic):
    1. explicit assignee (``context.explicit_assignee_id``) — validated via the
       reader (membership + activity + role); SYSTEM_USER_ID is never assignable
       (I28/ADR-054 §2.9) → ``SystemUserNotAssignable``.
    2. deal-scoped creator (``deals.created_by`` via DealGateway) — the creator
       is validated as an active member of the org; ``deals.created_by`` is NOT
       automatic proof of membership (G0-B contract — never infer).
    3. role pool (``RolePoolResolver.resolve_candidates``) — deterministic first
       candidate (pool order: joined_at ASC, id ASC).
    4. system user fallback (``SYSTEM_USER_ID`` recipient) + deterministic reason.

G0-B behavior: when the membership capability is not live (reader raises
``MembershipCapabilityUnavailable``), the chain does NOT fail hard — it records
``capability_unavailable`` and falls through to the next source (deal-scoped
validation / role pool) and ultimately the system fallback. The strict
``validate_explicit_candidate`` API, by contrast, PROPAGATES the capability
error (the caller decides).

Every expected no-candidate outcome returns a ``CandidateSelection`` with
``user_id=None`` + a stable deterministic ``reason`` — never a raise. Raises are
reserved for caller bugs (``SystemUserNotAssignable``, ``MissingRole``,
``SourceOrganizationMissing`` / ``SourceOrganizationMismatch`` for org-less /
cross-org deals) and unrecoverable gaps (``CandidateUnavailable`` when even the
system fallback is unavailable).

``membership_id`` is NOT exposed by the frozen OM read port (the ``Membership``
DTO carries no id, ADR-054 §9.1) — the field exists on ``CandidateSelection``
and stays ``None`` in v1; wiring the id requires an additive reader read (part 2
/ ADR).
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from backend.services.automation.domain.enums import AssignmentSource
from backend.services.automation.errors import (
    CandidateUnavailable,
    InactiveMember,
    MembershipCapabilityUnavailable,
    MissingRole,
    NoEligibleCandidate,
    SourceOrganizationMissing,
    SourceOrganizationMismatch,
    SystemUserNotAssignable,
)
from backend.services.automation.ports import (
    AssignmentCandidateProvider,
    AssignmentDecision,
    DealGateway,
    MemberRef,
    Membership,
    OrganizationMembershipReader,
    RolePoolResolver,
    TaskAssignmentContext,
)
from backend.services.organization.domain.models import SYSTEM_USER_ID

_SYSTEM_USER_UUID: UUID = UUID(SYSTEM_USER_ID)


@dataclass(frozen=True, slots=True)
class CandidateSelection:
    """Provider output with full provenance (plan §2).

    ``user_id=None`` + ``reason`` = deterministic no-candidate outcome.
    ``capability_unavailable`` = the membership capability (G0-B) was not live
    during resolution and the chain fell through instead of inferring.
    ``rejection_reason`` = the eligibility rejection reason for the LAST
    candidate attempt (``not_a_member`` / ``inactive_member`` / ``role_mismatch``).
    """

    user_id: UUID | None
    source: AssignmentSource
    matched_role: str | None = None
    membership_id: UUID | None = None
    reason: str | None = None
    capability_unavailable: bool = False
    rejection_reason: str | None = None

    def to_decision(self) -> AssignmentDecision:
        """Map to the frozen port DTO (frozen contract — provenance condensed)."""
        return AssignmentDecision(
            assignee_user_id=self.user_id,
            source=self.source,
            reason=self.reason or self.rejection_reason,
        )


class AssignmentCandidateProviderService:
    """B5-owned ``AssignmentCandidateProvider`` (plan §2 variant C v1).

    Composes only ports. Deterministic by construction: the chain order is
    fixed, the role pool is queried in its stable order, and every fallback
    produces the same reason string for the same inputs.
    """

    def __init__(
        self,
        *,
        reader: OrganizationMembershipReader,
        role_pool: RolePoolResolver,
        deal_gateway: DealGateway,
        system_user_id: UUID | None = None,
    ) -> None:
        self._reader = reader
        self._role_pool = role_pool
        self._deal_gateway = deal_gateway
        #: Fallback recipient (ADR-054 §2.9): the system user is the notification
        #: fallback target — never an actor identity, never a membership row.
        self._system_user_id = system_user_id or _SYSTEM_USER_UUID

    # ------------------------------------------------------------------ #
    # frozen AssignmentCandidateProvider contract                         #
    # ------------------------------------------------------------------ #

    async def resolve(self, context: TaskAssignmentContext) -> AssignmentDecision:
        """Return the assignment decision for the task context (full chain)."""
        return (await self.select_candidate(context)).to_decision()

    # ------------------------------------------------------------------ #
    # B5-owned public API                                                  #
    # ------------------------------------------------------------------ #

    async def validate_explicit_candidate(
        self,
        organization_id: UUID,
        user_id: UUID,
        *,
        role_key: str | None = None,
    ) -> Membership:
        """Strict explicit-candidate validation (raises on ineligible).

        Raises:
            SystemUserNotAssignable: user_id == SYSTEM_USER_ID (I28).
            NoEligibleCandidate: not a member / role mismatch.
            InactiveMember: member but not active (I24).
            MembershipCapabilityUnavailable: capability not live (G0-B) —
                propagated; the caller decides fallback + audit.
        """
        if user_id == self._system_user_id:
            raise SystemUserNotAssignable(str(user_id))
        result = await self._reader.validate_member(
            organization_id,
            user_id,
            role_keys={role_key} if role_key else None,
        )
        if not result.is_member:
            raise NoEligibleCandidate(
                organization_id, user_id, reasons=result.reasons
            )
        if not result.is_active:
            raise InactiveMember(organization_id, user_id)
        if not result.role_ok:
            raise NoEligibleCandidate(
                organization_id, user_id, reasons=result.reasons
            )
        membership = await self._reader.get_membership(organization_id, user_id)
        if membership is None:
            raise NoEligibleCandidate(
                organization_id, user_id, reasons=("not_a_member",)
            )
        return membership

    async def resolve_role_pool_candidates(
        self,
        organization_id: UUID,
        role_key: str,
        *,
        exclude_user_ids: set[UUID] | None = None,
    ) -> list[MemberRef]:
        """Active members of org with the role, deterministic order (I24).

        Raises:
            MissingRole: role_key is empty (no inference from global roles, I25).
        """
        if not role_key:
            raise MissingRole(organization_id)
        return await self._role_pool.resolve_candidates(
            organization_id, role_key, exclude_user_ids=exclude_user_ids
        )

    async def resolve_deal_scoped_candidate(
        self,
        organization_id: UUID,
        deal_id: UUID,
        *,
        role_key: str | None = None,
    ) -> CandidateSelection:
        """Deal-scoped candidate: ``deals.created_by`` + membership validation.

        The creator is NOT an automatic candidate — membership + activity (+
        optional role) are validated through the reader. Returns a selection
        (possibly ``user_id=None`` + reason) — never raises for expected
        rejection outcomes.

        Raises:
            SourceOrganizationMissing: the deal is org-less (org snapshot NULL) —
                org is never inferred through nullable joins (I17).
            SourceOrganizationMismatch: the deal's org differs from the context
                org — the snapshot is validated, never inferred.
        """
        ref = await self._deal_gateway.get_deal(deal_id)
        if ref is None:
            return CandidateSelection(
                None, AssignmentSource.DEAL_SCOPED, reason="deal_not_found"
            )
        if ref.organization_id is None:
            raise SourceOrganizationMissing(deal_id=deal_id)
        if ref.organization_id != organization_id:
            raise SourceOrganizationMismatch(
                expected=organization_id, actual=ref.organization_id
            )
        if ref.created_by is None:
            return CandidateSelection(
                None, AssignmentSource.DEAL_SCOPED, reason="deal_creator_missing"
            )
        creator = ref.created_by
        if creator == self._system_user_id:
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="deal_creator_is_system_user",
                rejection_reason="system_user_not_assignable",
            )
        try:
            membership = await self._reader.get_membership(
                organization_id, creator
            )
        except MembershipCapabilityUnavailable:
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="deal_scoped_capability_unavailable",
                capability_unavailable=True,
            )
        if membership is None:
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="creator_not_a_member",
                rejection_reason="not_a_member",
            )
        if membership.status != "active":
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="creator_inactive",
                rejection_reason="inactive_member",
            )
        if role_key and membership.role_key != role_key:
            return CandidateSelection(
                None,
                AssignmentSource.DEAL_SCOPED,
                reason="creator_role_mismatch",
                rejection_reason="role_mismatch",
            )
        return CandidateSelection(
            creator,
            AssignmentSource.DEAL_SCOPED,
            matched_role=membership.role_key,
            # NOTE: membership_id is not exposed by the frozen OM read port
            # (Membership DTO, ADR-054 §9.1) — stays None in v1.
            reason="deal_creator_validated",
        )

    async def select_candidate(
        self, context: TaskAssignmentContext
    ) -> CandidateSelection:
        """Deterministic full chain: explicit → deal-scoped → role pool → system.

        Never raises for expected no-candidate outcomes; ``capability_unavailable``
        is OR-ed through the chain and surfaced on the final selection.
        """
        reasons: list[str] = []
        capability_unavailable = False

        if context.explicit_assignee_id is not None:
            selection = await self._try_explicit(context)
            capability_unavailable = capability_unavailable or selection.capability_unavailable
            if selection.user_id is not None:
                return selection
            reasons.append(selection.reason or "explicit_rejected")

        if context.deal_id is not None:
            selection = await self._try_deal_scoped(context)
            capability_unavailable = capability_unavailable or selection.capability_unavailable
            if selection.user_id is not None:
                return selection
            reasons.append(selection.reason or "deal_scoped_rejected")

        if context.required_role:
            selection = await self._try_role_pool(context)
            capability_unavailable = capability_unavailable or selection.capability_unavailable
            if selection.user_id is not None:
                return selection
            reasons.append(selection.reason or "role_pool_empty")
        else:
            reasons.append("missing_role")

        if self._system_user_id is None:
            raise CandidateUnavailable(
                organization_id=context.organization_id,
                details={"reasons": reasons, "reason": "system_fallback_unavailable"},
            )
        return CandidateSelection(
            user_id=self._system_user_id,
            source=AssignmentSource.SYSTEM,
            reason="system_fallback:" + ";".join(r for r in reasons if r),
            capability_unavailable=capability_unavailable,
        )

    # ------------------------------------------------------------------ #
    # chain internals                                                      #
    # ------------------------------------------------------------------ #

    async def _try_explicit(self, context: TaskAssignmentContext) -> CandidateSelection:
        user_id = context.explicit_assignee_id
        assert user_id is not None
        if user_id == self._system_user_id:
            raise SystemUserNotAssignable(str(user_id))
        try:
            result = await self._reader.validate_member(
                context.organization_id,
                user_id,
                role_keys={context.required_role} if context.required_role else None,
            )
        except MembershipCapabilityUnavailable:
            return CandidateSelection(
                None,
                AssignmentSource.EXPLICIT,
                reason="explicit_capability_unavailable",
                capability_unavailable=True,
            )
        if not result.is_member:
            return CandidateSelection(
                None,
                AssignmentSource.EXPLICIT,
                reason="explicit_not_a_member",
                rejection_reason="not_a_member",
            )
        if not result.is_active:
            return CandidateSelection(
                None,
                AssignmentSource.EXPLICIT,
                reason="explicit_inactive",
                rejection_reason="inactive_member",
            )
        if not result.role_ok:
            return CandidateSelection(
                None,
                AssignmentSource.EXPLICIT,
                reason="explicit_role_mismatch",
                rejection_reason="role_mismatch",
            )
        return CandidateSelection(
            user_id,
            AssignmentSource.EXPLICIT,
            matched_role=context.required_role,
            reason="explicit_validated",
        )

    async def _try_deal_scoped(self, context: TaskAssignmentContext) -> CandidateSelection:
        return await self.resolve_deal_scoped_candidate(
            context.organization_id,
            context.deal_id,
            role_key=context.required_role,
        )

    async def _try_role_pool(self, context: TaskAssignmentContext) -> CandidateSelection:
        role_key = context.required_role
        if not role_key:
            return CandidateSelection(
                None, AssignmentSource.ROLE_POOL, reason="missing_role"
            )
        try:
            candidates = await self._role_pool.resolve_candidates(
                context.organization_id, role_key
            )
        except MembershipCapabilityUnavailable:
            return CandidateSelection(
                None,
                AssignmentSource.ROLE_POOL,
                reason="role_pool_capability_unavailable",
                capability_unavailable=True,
            )
        if not candidates:
            return CandidateSelection(
                None, AssignmentSource.ROLE_POOL, reason="role_pool_empty"
            )
        # Deterministic pick: the pool contract returns joined_at ASC, id ASC.
        pick = candidates[0]
        return CandidateSelection(
            pick.user_id,
            AssignmentSource.ROLE_POOL,
            matched_role=pick.role_key,
            reason="role_pool_first",
        )
