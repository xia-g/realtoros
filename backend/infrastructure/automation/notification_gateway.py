"""SQLAlchemyNotificationGateway — the production NotificationGateway (N1 writer).

Infrastructure adapter (allowed to import SQLAlchemy) implementing the frozen
``NotificationGateway`` Protocol from ``backend/services/automation/ports.py``
(plan §14 N1–N4, S7 decisions D1/D3/D4/D7): it persists a notification-request
row into ``notifications`` (reused table, migration 056) in the CALLER's
transaction — flush-only, NEVER commits, NEVER delivers, NEVER picks a channel,
NEVER hardcodes or infers a recipient.

Contract (S7 §9 error model):

- org is ALWAYS required (I5/I17): a request without ``organization_id`` raises
  ``SourceOrganizationMissing`` — no org-less automation notification.
- recipient: ``user_id`` is the RESOLVED recipient at creation time (N3). None is
  a STABLE, allowed outcome (escalation without a resolved recipient persists
  with ``user_id = NULL`` — 056 dropped NOT NULL). SYSTEM_USER_ID is never a
  tenant recipient (I28 / ADR-054 §2.9) → ``InvalidActorIdentity``. When an
  ``OrganizationMembershipReader`` is wired, an active-membership check is the
  defense-in-depth backstop (foreign-org/non-member → ``NoEligibleCandidate``);
  G0-B pass-through: if the membership capability is not live
  (``MembershipCapabilityUnavailable``), validation is SKIPPED — the gateway
  never re-resolves (the S3/S4 caller already resolved within the deal's org).
- source identity: ``source_aggregate_type`` / ``source_aggregate_id`` are both
  set or both absent (provenance consistency); the type is a non-empty string.
- dedup (N4): a stable ``dedup_key`` makes repeated commands idempotent —
  lookup-first, then the partial UNIQUE backstop (056) as the race-proof guard.
  The STORED key is org-namespaced (``{organization_id}:{dedup_key}``): the
  global partial UNIQUE index cannot collide across orgs with equivalent
  semantic keys (org-local scope key). An idempotent duplicate returns the
  EXISTING request id (stable result); a conflicting duplicate (same key,
  different request content) raises ``DuplicateCommand`` (stable conflict).
- flush-only: the caller's service owns the transaction boundary — a rolled-back
  command removes the row (atomicity is observable in the DB, proven by the S3
  integration battery).

Feature flag (plan §15, S7 §5): ``enabled=False`` (the
``AUTOMATION_NOTIFICATION_REQUESTS_ENABLED`` default) makes the gateway raise
``NotificationRequestsDisabled`` — the disabled mode is EXPLICIT (no silent
notification drop); rollback = flip the flag back.

Observability (S7c, plan §17.1/§17.2): every outcome is recorded — created /
deduplicated / failures counters (metrics, org-less names — plan §11.2) and
structured stdlib-log events (``notification_request_created`` /
``_deduplicated`` / ``_rejected`` / ``_org_mismatch``; %s positional args
only, pinned by the AST regression guard). The companion
``SQLAlchemyNotificationRequestReader`` (same module) implements the
org-less ``NotificationRequestReader`` port for the health snapshot — read
only, never org-scoped (I28), never delivery.
"""

from __future__ import annotations

import logging
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.automation.repositories._base import ensure_utc
from backend.models.notification import Notification
from backend.services.automation.errors import (
    DuplicateCommand,
    InvalidActorIdentity,
    MembershipCapabilityUnavailable,
    NoEligibleCandidate,
    NotificationRequestsDisabled,
    SourceOrganizationMissing,
)
from backend.services.automation.observability import (
    NOTIFICATION_REQUESTS_CREATED_TOTAL,
    NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL,
    NOTIFICATION_REQUEST_FAILURES_TOTAL,
    AutomationMetrics,
)
from backend.services.automation.ports import NotificationRequest
from backend.services.organization.ports import OrganizationMembershipReader

logger = logging.getLogger("automation.notification_gateway")

#: Column ceiling for the stored (org-namespaced) dedup_key — mirrors the 056
#: VARCHAR(255) column; the org prefix (36 + ':') is included in the budget.
DEDUP_KEY_MAX_LENGTH = 255

#: Source-aggregate type column ceiling (056 VARCHAR(50)).
SOURCE_AGGREGATE_TYPE_MAX_LENGTH = 50

#: Physical canonical value of the request state awaiting delivery. The
#: delivery contract (S7c §delivery) NAMES this state "requested"
#: (``notification.requested.v1``); the column value stays ``pending`` for
#: legacy E11 compatibility (``GET /pending``) — same row, same semantics.
REQUEST_STATUS_PENDING = "pending"

#: Fields that identify the REQUEST (stable content fingerprint). ``payload``
#: (data drift) and ``requested_at`` (timestamp drift) deliberately excluded.
_FINGERPRINT_FIELDS = (
    "notification_type",
    "organization_id",
    "user_id",
    "source_aggregate_type",
    "source_aggregate_id",
    "deal_id",
    "task_id",
    "workflow_id",
    "template_key",
    "title",
    "body",
)


class SQLAlchemyNotificationGateway:
    """Production ``NotificationGateway`` over ``notifications`` (N1 writer)."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        membership_reader: OrganizationMembershipReader | None = None,
        system_user_id: UUID | None = None,
        enabled: bool = True,
        metrics: AutomationMetrics | None = None,
    ) -> None:
        self._session = session
        self._membership_reader = membership_reader
        self._system_user_id = system_user_id
        self._enabled = enabled
        self._metrics = metrics

    # ------------------------------------------------------------------ #
    # frozen port                                                       #
    # ------------------------------------------------------------------ #

    async def create_request(self, request: NotificationRequest) -> UUID:
        """Persist a notification request row (same tx as the caller's action).

        Returns the NEW row id, or the EXISTING row id for an idempotent
        duplicate (stable result, N4). Conflicting duplicates raise
        ``DuplicateCommand`` (stable conflict, S7 §9).

        Observability (S7c): every outcome is recorded — created /
        deduplicated / failures (metrics, plan §17.2) and a structured log
        event (``notification_request_created`` /
        ``notification_request_deduplicated`` / ``notification_request_rejected``
        / ``notification_request_org_mismatch``).
        """
        try:
            return await self._create_request(request)
        except Exception as exc:
            self._record_rejection(exc, request)
            raise

    async def _create_request(self, request: NotificationRequest) -> UUID:
        if not self._enabled:
            raise NotificationRequestsDisabled()

        if request.organization_id is None:
            raise SourceOrganizationMissing(
                details={"reason": "notification_request_without_org"}
            )

        await self._validate_recipient(request)
        self._validate_source_identity(request)

        scoped_dedup = self._scoped_dedup_key(request)

        # Lookup-first (N4): an existing request is the stable idempotent result.
        if scoped_dedup is not None:
            existing = await self._find_by_dedup(scoped_dedup)
            if existing is not None:
                self._assert_not_conflicting(request, existing)
                self._record_deduplicated(existing["id"], request, scoped_dedup)
                return existing["id"]

        rid = uuid4()
        try:
            # SAVEPOINT: a UNIQUE violation (concurrent duplicate) rolls back
            # ONLY the request insert — the caller's transaction stays usable
            # for the re-lookup and the stable result.
            async with self._session.begin_nested():
                await self._session.execute(
                    insert(Notification).values(**self._insert_values(request, rid))
                )
        except IntegrityError:
            if scoped_dedup is None:
                raise
            # Race-proof backstop (056 partial UNIQUE): the row landed between
            # the lookup and the insert — resolve to the stable result.
            existing = await self._find_by_dedup(scoped_dedup)
            if existing is None:
                raise
            self._assert_not_conflicting(request, existing)
            self._record_deduplicated(existing["id"], request, scoped_dedup)
            return existing["id"]

        self._record_created(rid, request, scoped_dedup)
        return rid

    # ------------------------------------------------------------------ #
    # validation                                                          #
    # ------------------------------------------------------------------ #

    async def _validate_recipient(self, request: NotificationRequest) -> None:
        user_id = request.user_id
        if user_id is None:
            # N3: no resolved recipient is a STABLE outcome (056 dropped the
            # NOT NULL) — escalation without a recipient persists with NULL.
            return
        if self._system_user_id is not None and user_id == self._system_user_id:
            # I28 / ADR-054 §2.9: SYSTEM_USER_ID is never a tenant recipient —
            # the gateway never infers/writes it (D4: no hardcoded recipient).
            raise InvalidActorIdentity(
                "SYSTEM_USER_ID is never a tenant recipient (I28, ADR-054 §2.9)"
            )
        if self._membership_reader is not None:
            try:
                is_member = await self._membership_reader.is_active_member(
                    request.organization_id, user_id
                )
            except MembershipCapabilityUnavailable:
                # G0-B pass-through: capability not live → skip the backstop
                # (the S3/S4 caller already resolved the recipient in-org).
                return
            if not is_member:
                raise NoEligibleCandidate(
                    request.organization_id,
                    user_id,
                    reasons=("not_a_member",),
                )

    def _validate_source_identity(self, request: NotificationRequest) -> None:
        stype, sid = request.source_aggregate_type, request.source_aggregate_id
        if (stype is None) != (sid is None):
            raise InvalidActorIdentity(
                "source_aggregate_type and source_aggregate_id must be both set "
                "or both None (source identity consistency)"
            )
        if stype is not None:
            if not stype.strip():
                raise InvalidActorIdentity(
                    "source_aggregate_type must be a non-empty string"
                )
            if len(stype) > SOURCE_AGGREGATE_TYPE_MAX_LENGTH:
                raise InvalidActorIdentity(
                    f"source_aggregate_type exceeds "
                    f"{SOURCE_AGGREGATE_TYPE_MAX_LENGTH} chars"
                )

    # ------------------------------------------------------------------ #
    # dedup (N4)                                                          #
    # ------------------------------------------------------------------ #

    def _scoped_dedup_key(self, request: NotificationRequest) -> str | None:
        """Org-namespaced stored key — org-local semantic scope (S7b contract).

        ``dedup_key`` semantics are org-local: two orgs may produce equivalent
        semantic keys without colliding on the GLOBAL partial UNIQUE backstop
        (056). The namespace also makes cross-org lookups impossible by
        construction. ``None`` when the request carries no dedup intent.
        """
        if request.dedup_key is None:
            return None
        scoped = f"{request.organization_id}:{request.dedup_key}"
        if len(scoped) > DEDUP_KEY_MAX_LENGTH:
            raise InvalidActorIdentity(
                f"scoped dedup_key exceeds {DEDUP_KEY_MAX_LENGTH} chars "
                f"(organization prefix + {DEDUP_KEY_MAX_LENGTH - 37} max semantic key)"
            )
        return scoped

    async def _find_by_dedup(self, scoped_dedup: str) -> dict | None:
        result = await self._session.execute(
            select(
                Notification.id,
                Notification.notification_type,
                Notification.organization_id,
                Notification.user_id,
                Notification.source_aggregate_type,
                Notification.source_aggregate_id,
                Notification.deal_id,
                Notification.task_id,
                Notification.workflow_id,
                Notification.template_key,
                Notification.title,
                Notification.body,
            ).where(Notification.dedup_key == scoped_dedup)
        )
        row = result.first()
        if row is None:
            return None
        return dict(row._mapping)

    def _assert_not_conflicting(
        self, request: NotificationRequest, existing: dict
    ) -> None:
        """Idempotent duplicate vs conflicting duplicate intent (S7 §9).

        Same dedup_key + identical request content → stable no-op (return the
        existing id). Same key + DIFFERENT content → caller bug → stable
        ``DuplicateCommand`` conflict.
        """
        for field in _FINGERPRINT_FIELDS:
            requested = getattr(request, field)
            stored = existing.get(field)
            if isinstance(stored, UUID):
                stored = str(stored)
            if isinstance(requested, UUID):
                requested = str(requested)
            # Column normalization (056): the gateway stores ``title or ""`` —
            # an empty/None title round-trips as ""; NULLABLE text columns
            # (body) read back as None for NULL. Treat None == "" as the same
            # content, so an idempotent retry carrying None matches its stored
            # row ("" / NULL) instead of raising a false conflict.
            if requested is None:
                requested = ""
            if stored is None:
                stored = ""
            if requested != stored:
                raise DuplicateCommand(
                    str(request.dedup_key),
                    details={
                        "reason": "conflicting_duplicate",
                        "field": field,
                        "organization_id": str(request.organization_id),
                    },
                )

    # ------------------------------------------------------------------ #
    # insert                                                              #
    # ------------------------------------------------------------------ #

    def _insert_values(self, request: NotificationRequest, rid: UUID) -> dict:
        return {
            "id": rid,
            "notification_type": request.notification_type,
            "organization_id": request.organization_id,
            "user_id": request.user_id,
            "title": request.title or "",
            "body": request.body,
            "payload": request.payload,
            "status": REQUEST_STATUS_PENDING,
            "dedup_key": self._scoped_dedup_key(request),
            "source_aggregate_type": request.source_aggregate_type,
            "source_aggregate_id": request.source_aggregate_id,
            "deal_id": request.deal_id,
            "task_id": request.task_id,
            "workflow_id": request.workflow_id,
            "template_key": request.template_key,
            "causation_id": request.causation_id,
            "correlation_id": request.correlation_id,
            "requested_at": request.requested_at,
        }

    # ------------------------------------------------------------------ #
    # observability (S7c) — metrics + structured logs (plan §17.1/§17.2)  #
    #                                                                     #
    # Metric names carry NO org/work dimensions (plan §11.2); org ids only #
    # appear in the LOG message (bounded, per-event — not a label).        #
    # ------------------------------------------------------------------ #

    def _record_created(
        self,
        rid: UUID,
        request: NotificationRequest,
        scoped_dedup: str | None,
    ) -> None:
        if self._metrics is not None:
            self._metrics.increment(NOTIFICATION_REQUESTS_CREATED_TOTAL)
        logger.info(
            "notification_request_created notification_id=%s org=%s type=%s "
            "dedup=%s source=%s",
            rid,
            request.organization_id,
            request.notification_type,
            scoped_dedup or "-",
            request.source_aggregate_type or "-",
        )

    def _record_deduplicated(
        self,
        existing_id: UUID,
        request: NotificationRequest,
        scoped_dedup: str | None,
    ) -> None:
        if self._metrics is not None:
            self._metrics.increment(NOTIFICATION_REQUESTS_DEDUPLICATED_TOTAL)
        logger.info(
            "notification_request_deduplicated notification_id=%s org=%s "
            "type=%s dedup=%s",
            existing_id,
            request.organization_id,
            request.notification_type,
            scoped_dedup or "-",
        )

    def _record_rejection(self, exc: Exception, request: NotificationRequest) -> None:
        if self._metrics is not None:
            self._metrics.increment(NOTIFICATION_REQUEST_FAILURES_TOTAL)
        org = request.organization_id
        org_part = f"org={org}" if org is not None else "org=<missing>"
        reason = getattr(exc, "details", {}).get("reason", type(exc).__name__)
        code = getattr(exc, "code", "AUTOMATION_ERROR")
        if isinstance(exc, (SourceOrganizationMissing, NoEligibleCandidate)):
            # Org-scope violations: request without org (I5/I17) or a
            # recipient outside the request's org (foreign-org recipient).
            logger.warning(
                "notification_request_org_mismatch reason=%s code=%s %s type=%s",
                reason,
                code,
                org_part,
                request.notification_type,
            )
        else:
            logger.warning(
                "notification_request_rejected reason=%s code=%s %s type=%s",
                reason,
                code,
                org_part,
                request.notification_type,
            )


class SQLAlchemyNotificationRequestReader:
    """Production ``NotificationRequestReader`` (S7c) — org-less aggregates.

    Read-only, never writes, never org-scoped: counts and the oldest pending
    ``requested_at`` ONLY (I28 — no tenant rows leave the repository). Used by
    ``NotificationHealthBuilder`` for the health snapshot + gauges.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def count_pending(self) -> int:
        """Org-less count of requests awaiting delivery (status ``pending``)."""
        result = await self._session.execute(
            select(func.count())
            .select_from(Notification)
            .where(Notification.status == REQUEST_STATUS_PENDING)
        )
        return int(result.scalar_one())

    async def oldest_pending_requested_at(self):
        """Org-less oldest pending request ``requested_at`` (None when empty).

        Automation-originated rows carry ``requested_at`` (I18, 056); legacy
        rows have NULL and are invisible to the age gauge (``min`` skips NULL).
        """
        result = await self._session.execute(
            select(func.min(Notification.requested_at)).where(
                Notification.status == REQUEST_STATUS_PENDING
            )
        )
        raw = result.scalar_one()
        # I18: normalize to aware UTC (SQLite round-trips naive — same
        # convention as the repository adapters, repositories/_base.py).
        return ensure_utc(raw) if raw is not None else None
