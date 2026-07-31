"""B3 Phase 4: Compliance Gate — ALLOW/DENY before DealLifecycleService.transition().

ComplianceService runs pre-transition checks:
  1. All required documents uploaded?
  2. All required checkpoints completed?
  3. SLA not breached?
  4. No duplicate transitions?

Returns ComplianceResult (ALLOW/DENY/NEEDS_REVIEW).
Emits compliance.check_failed / compliance.check_passed to event_outbox.

Never mutates Deal state. Read-only on Deal + related entities.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.domain_events import (
    DomainEvent,
    EVENT_COMPLIANCE_CHECK_FAILED,
    EVENT_COMPLIANCE_CHECK_PASSED,
)
from backend.core.integration_event import EventAdapter
from backend.core.logging import get_logger
from backend.models.deal import Deal

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════════════
# Domain types
# ═══════════════════════════════════════════════════════════════════


class ComplianceDecision(StrEnum):
    """Result of a compliance check."""

    ALLOW = "ALLOW"
    DENY = "DENY"
    NEEDS_REVIEW = "NEEDS_REVIEW"


@dataclass
class ComplianceResult:
    """Result of check_transition().

    Attributes:
        decision: ALLOW, DENY, or NEEDS_REVIEW
        reasons: List of human-readable reasons why transition is blocked
        requires_documents: Document types that are missing
        requires_checkpoints: Checkpoint keys that are incomplete
    """

    decision: ComplianceDecision
    reasons: list[str] = field(default_factory=list)
    requires_documents: list[str] = field(default_factory=list)
    requires_checkpoints: list[str] = field(default_factory=list)

    @property
    def is_allowed(self) -> bool:
        return self.decision == ComplianceDecision.ALLOW

    @property
    def is_denied(self) -> bool:
        return self.decision == ComplianceDecision.DENY


@dataclass
class DocumentRequirement:
    """A single document requirement for a deal transition."""

    document_type: str
    required: bool
    uploaded: bool
    status: str  # missing / uploaded / validated


@dataclass
class DocumentValidation:
    """Result of validate_documents()."""

    all_valid: bool
    missing: list[str] = field(default_factory=list)
    invalid: list[str] = field(default_factory=list)
    valid: list[str] = field(default_factory=list)


# ═══════════════════════════════════════════════════════════════════
# Service
# ═══════════════════════════════════════════════════════════════════


class ComplianceService:
    """Compliance Gate: pre-transition checks before DealLifecycleService.transition().

    Read-only on Deal state. Emits compliance events to event_outbox.
    Never mutates any entity — ALLOW/DENY is the only output.

    Injection pattern (optional dependency injection in DealLifecycleService):
        compliance = ComplianceService(session)
        result = await compliance.check_transition(deal, target_status)
        if not result.is_allowed:
            raise TransitionBlocked(result.reasons)
        await lifecycle.transition(deal, target_status)
    """

    def __init__(
        self,
        session: AsyncSession,
    ):
        self.session = session

    # ── Core gate ───────────────────────────────────────────────────

    async def check_transition(
        self,
        deal: Deal,
        target_status: str,
    ) -> ComplianceResult:
        """Run all compliance checks before allowing a transition.

        Args:
            deal: The Deal ORM instance.
            target_status: The target deal.status value.

        Returns:
            ComplianceResult with decision=ALLOW if all checks pass,
            otherwise DENY with detailed reasons.
        """
        reasons: list[str] = []
        missing_docs: list[str] = []
        missing_cps: list[str] = []

        # ── Check 1: Required documents ─────────────────────────
        doc_validation = await self.validate_documents(deal)
        if not doc_validation.all_valid:
            # Only block on truly missing required docs
            if doc_validation.missing:
                missing_docs = doc_validation.missing
                reasons.append(
                    f"Missing required documents: {', '.join(missing_docs)}"
                )

        # ── Check 2: Required checkpoints ───────────────────────
        missing_cps = await self._check_required_checkpoints(deal, target_status)
        if missing_cps:
            reasons.append(
                f"Incomplete checkpoints for transition "
                f"{deal.status}→{target_status}: {', '.join(missing_cps)}"
            )

        # ── Check 3: SLA breach ─────────────────────────────────
        sla_breached = await self._check_sla_breach(deal)
        if sla_breached:
            reasons.append(
                "SLA is breached for the current deal stage — "
                "resolve before transitioning"
            )

        # ── Check 4: Duplicate transition ───────────────────────
        is_duplicate = await self._check_duplicate_transition(deal, target_status)
        if is_duplicate:
            reasons.append(
                f"Duplicate transition to '{target_status}' detected "
                f"— already in event_outbox"
            )

        # ── Decision ────────────────────────────────────────────
        if not reasons:
            await self._emit_compliance_event(
                deal,
                target_status,
                event_type=EVENT_COMPLIANCE_CHECK_PASSED,
            )
            return ComplianceResult(decision=ComplianceDecision.ALLOW)

        await self._emit_compliance_event(
            deal,
            target_status,
            event_type=EVENT_COMPLIANCE_CHECK_FAILED,
            extra_payload={"reasons": reasons},
        )

        return ComplianceResult(
            decision=ComplianceDecision.DENY,
            reasons=reasons,
            requires_documents=missing_docs,
            requires_checkpoints=missing_cps,
        )

    # ── Document check ──────────────────────────────────────────────

    async def required_documents(
        self,
        deal: Deal,
        target: str | None = None,
    ) -> list[DocumentRequirement]:
        """Return the list of document requirements for this deal.

        Reads from document_requirements (global template) and
        deal_document_packages (deal-specific status).

        Args:
            deal: The Deal ORM instance.
            target: Optional target status (unused for now; future: per-stage rules).

        Returns:
            List of DocumentRequirement with their statuses.
        """
        rows = await self.session.execute(
            text(
                """
                SELECT
                    dr.document_type,
                    dr.is_required,
                    COALESCE(ddp.status, 'missing') AS status,
                    CASE WHEN ddp.document_id IS NOT NULL THEN true ELSE false END AS uploaded
                FROM document_requirements dr
                LEFT JOIN deal_document_packages ddp
                    ON ddp.requirement_id = dr.id AND ddp.deal_id = :deal_id
                WHERE dr.deal_type = :deal_type
                   OR dr.deal_type = 'any'
                ORDER BY dr.sort_order
                """
            ),
            {"deal_id": deal.id, "deal_type": deal.deal_type},
        )
        results = rows.mappings().all()

        return [
            DocumentRequirement(
                document_type=row["document_type"],
                required=row["is_required"],
                uploaded=row["uploaded"],
                status=row["status"],
            )
            for row in results
        ]

    async def validate_documents(self, deal: Deal) -> DocumentValidation:
        """Validate that all required documents are present for this deal.

        Returns:
            DocumentValidation with lists of missing, invalid, and valid docs.
        """
        reqs = await self.required_documents(deal)
        missing: list[str] = []
        invalid: list[str] = []
        valid: list[str] = []

        for req in reqs:
            if not req.required:
                continue
            if req.status == "missing":
                missing.append(req.document_type)
            elif not req.uploaded:
                invalid.append(req.document_type)
            else:
                valid.append(req.document_type)

        return DocumentValidation(
            all_valid=(len(missing) == 0 and len(invalid) == 0),
            missing=missing,
            invalid=invalid,
            valid=valid,
        )

    # ── Private: checkpoint check ────────────────────────────────────

    async def _check_required_checkpoints(
        self, deal: Deal, target_status: str
    ) -> list[str]:
        """Check if required checkpoints for the current→target transition are done.

        Reads from deal_checkpoints using the REQUIRED_CHECKPOINTS table
        from DealLifecycleService.
        """
        from backend.services.deal_lifecycle_service import REQUIRED_CHECKPOINTS

        transition_key = (deal.status, target_status)
        required_keys = REQUIRED_CHECKPOINTS.get(transition_key, [])
        if not required_keys:
            return []

        rows = await self.session.execute(
            text(
                """
                SELECT checkpoint_key, is_completed
                FROM deal_checkpoints
                WHERE deal_id = :deal_id
                  AND checkpoint_key = ANY(:keys)
                """
            ),
            {"deal_id": deal.id, "keys": required_keys},
        )
        completed_map = {row.checkpoint_key: row.is_completed for row in rows}

        return [key for key in required_keys if not completed_map.get(key, False)]

    # ── Private: SLA breach ─────────────────────────────────────────

    async def _check_sla_breach(self, deal: Deal) -> bool:
        """Check if the current stage SLA is breached.

        Reads from deal_slas. Returns True if breached.
        """
        row = await self.session.execute(
            text(
                """
                SELECT 1
                FROM deal_slas
                WHERE deal_id = :deal_id
                  AND status = 'breached'
                LIMIT 1
                """
            ),
            {"deal_id": deal.id},
        )
        return row.scalar() is not None

    # ── Private: duplicate transition ───────────────────────────────

    async def _check_duplicate_transition(
        self, deal: Deal, target_status: str
    ) -> bool:
        """Check if this exact transition already exists in event_outbox.

        Prevents duplicate transition events within a time window (5 min).
        """
        row = await self.session.execute(
            text(
                """
                SELECT 1
                FROM event_outbox
                WHERE aggregate_type = 'Deal'
                  AND aggregate_id = :deal_id
                  AND event_type = 'deal.status_changed'
                  AND payload::text LIKE :pattern
                  AND created_at > NOW() - INTERVAL '5 minutes'
                LIMIT 1
                """
            ),
            {
                "deal_id": str(deal.id),
                "pattern": f'%"new_status":"{target_status}"%',
            },
        )
        return row.scalar() is not None

    # ── Private: event emission ─────────────────────────────────────

    async def _emit_compliance_event(
        self,
        deal: Deal,
        target_status: str,
        *,
        event_type: str,
        extra_payload: dict | None = None,
    ) -> None:
        """Emit compliance event via DomainEvent → EventAdapter → INSERT into event_outbox."""
        payload = {
            "deal_id": str(deal.id),
            "organization_id": str(deal.organization_id) if deal.organization_id else None,
            "current_status": deal.status,
            "target_status": target_status,
            "lifecycle_stage": getattr(deal, "lifecycle_stage", None),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if extra_payload:
            payload.update(extra_payload)

        domain_event = DomainEvent(
            event_type=event_type,
            entity_type="Deal",
            entity_id=deal.id,
            actor_id="system",
            payload=payload,
        )

        integration_event = EventAdapter.to_integration(
            domain_event,
            aggregate_type="Deal",
            metadata={
                "producer": "compliance-gate",
                "deal_id": str(deal.id),
            },
        )

        event_dict = integration_event.to_dict()
        await self.session.execute(
            text(
                """
                INSERT INTO event_outbox (
                    id, event_type, aggregate_type, aggregate_id,
                    payload, metadata, status
                ) VALUES (
                    :id, :event_type, :aggregate_type, :aggregate_id,
                    :payload, :metadata, 'pending'
                )
                ON CONFLICT (id) DO UPDATE
                SET status = 'pending',
                    metadata = EXCLUDED.metadata,
                    created_at = NOW()
                """
            ),
            {
                "id": str(integration_event.event_id),
                "event_type": integration_event.event_type,
                "aggregate_type": integration_event.aggregate_type,
                "aggregate_id": integration_event.aggregate_id,
                "payload": json.dumps(event_dict, default=str),
                "metadata": json.dumps(integration_event.metadata or {}, default=str),
            },
        )

        logger.info(
            "compliance_event_enqueued",
            event_type=event_type,
            deal_id=str(deal.id),
            current=deal.status,
            target=target_status,
            correlation_id=domain_event.correlation_id,
        )
