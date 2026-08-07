"""SLA overdue scan — backup breach detector (P6a, plan P6 / freeze R5).

The periodic SLA scan is the BACKUP breach detector: the reactive path
(``SLAService.check_overdue`` on deal flows) is the primary emitter of
``sla.breached``; the scan re-discovers overdue SLAs from the canonical read
model (``deal_slas``) so a failed/skipped reactive path never leaves an SLA
silently "rotten" (R5).

Responsibilities (task P6a §3):
- canonical source: ``deal_slas`` via a read-only candidate reader (I24 —
  Automation never writes deal_slas; the writer stays SLAService);
- bounded batches: keyset cursor on ``(due_date, sla_id)``, batch limit,
  ``max_batches`` per execution — the backlog stays for the next scan;
- I19 boundary: ``SlaDeadline(due_date).is_breached(now)`` — the ONE
  implementation of the next-day-UTC-exclusive boundary (plan §10.1);
- distinguishes completed/closed SLAs (status filter) and identifies NEWLY
  overdue ones (status NOT IN breached/completed);
- resolves the deal org (``DealGateway``) and SKIPS org-less deals with audit
  (O2, plan §11.2 ``automation_skip_no_org``);
- enqueues the S8 sla_breach B5 path IDEMPOTENTLY by emitting the SLA-owned
  ``sla.breached`` event through the canonical SLAService path (see the
  event-vs-direct-command decision in p6-sla-audit.md §4): the status-guarded
  CAS transition (``SLAService.emit_breach``) + consumer event_id dedup + B5
  adapter UNIQUE(job_key, attempt) make repeated scans / restarts / multiple
  leaders / event replay / S6 retries duplicate-free;
- outcomes through S6 conventions: dependency-not-wired →
  ``PERMANENT_DEPENDENCY_REJECTION`` (visible poison), transient DB/emitter
  failures propagate for ``classify_failure`` (retryable), malformed rows are
  ISOLATED by the reader (skipped + audited — the scan itself succeeds).

NEVER: direct notification, provider messages, Workflow mutation, duplicate
TaskOrchestrator logic, unbounded scans.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Protocol, runtime_checkable
from uuid import UUID

from backend.services.automation.domain.execution import (
    ExecutionContext,
    ExecutionHandler,
    ExecutionOutcome,
    ExecutionWork,
)
from backend.services.automation.domain.failure import FailureClassification, HandlerFailure
from backend.services.automation.domain.primitives import (
    IdempotencyKey,
    require_utc_aware,
)
from backend.services.automation.ports import AuditEntry, AuditWriter, Clock, DealGateway, UTCClock
from backend.services.automation.sla.deadline import SlaDeadline

#: Frozen scan config (plan §7.3: batch size 500 for SLA scan; the number of
#: batches per execution bounds one run — the backlog stays for the next scan).
SCAN_BATCH_SIZE_DEFAULT: int = 500
SCAN_MAX_BATCHES_DEFAULT: int = 10

#: Audit vocabulary (plan §11.2; org-less skip uses the FROZEN event name).
AUDIT_BREACH_EMITTED = "sla_scan_breach_emitted"
AUDIT_SKIP_NO_DEAL = "sla_scan_skip_no_deal"
AUDIT_SKIP_NO_ORG = "automation_skip_no_org"  # frozen plan §11.2 name
AUDIT_SCAN_COMPLETED = "sla_scan_completed"


# ---------------------------------------------------------------------------
# Read-model DTOs (canonical source: deal_slas, owner SLAService)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SLAScanCandidate:
    """Read-only snapshot of one open deal_slas row (I24 read contract).

    Mirrors the canonical columns; the scan NEVER mutates it — the canonical
    transition happens inside SLAService (the owner).
    """

    sla_id: UUID
    deal_id: UUID
    stage_key: str
    sla_type: str
    due_date: date
    status: str
    progress: float | None = None


@dataclass(frozen=True, slots=True)
class SLAScanCursor:
    """Keyset cursor — bounded, deterministic ordering ``(due_date, sla_id)``."""

    due_date: date
    sla_id: UUID


@dataclass(frozen=True, slots=True)
class SLAScanPage:
    """One bounded page of candidates + the resume cursor.

    ``next_cursor`` is None when the page was not full (scan exhausted).
    ``malformed_skipped`` counts rows the reader could not parse — they are
    ISOLATED (skipped + surfaced here) so one bad row never fails the scan.
    """

    candidates: tuple[SLAScanCandidate, ...]
    next_cursor: SLAScanCursor | None = None
    malformed_skipped: int = 0


@runtime_checkable
class SLAOverdueCandidateReader(Protocol):
    """Read-only candidate query over ``deal_slas`` (I19/I24).

    Returns open (pending/active/warning), not-yet-breached SLAs whose
    DATE deadline is strictly before ``before`` (the UTC date at scan time —
    ``due_date < before`` is exactly ``SlaDeadline.is_breached(now)`` for a
    UTC-aware now, plan §10.2). Ordered by ``(due_date, sla_id)`` ascending —
    deterministic across scans. The reader never writes.
    """

    async def find_overdue_candidates(
        self,
        *,
        before: date,
        limit: int,
        cursor: SLAScanCursor | None = None,
    ) -> SLAScanPage:
        """Return the next bounded page of overdue candidates."""
        ...


@runtime_checkable
class SLABreachEmitter(Protocol):
    """Canonical breach emission for one scanned SLA (I19/I24).

    Delegates to SLAService (the deal_slas owner): performs the status-guarded
    transition (pending/active/warning → breached, CAS) and enqueues the
    SLA-owned ``sla.breached`` event into event_outbox — AT MOST ONCE per SLA
    lifetime (the idempotency anchor, task P6a §5).

    Precondition (caller/scan): the SLA is newly overdue per I19
    (``SlaDeadline.is_breached``). The emitter does NOT re-evaluate the
    boundary (single implementation lives in ``SlaDeadline``, plan §10.1 T2).
    Returns True when the breach event was emitted (first transition).
    """

    async def emit_breach(
        self,
        candidate: SLAScanCandidate,
        *,
        occurrence_key: IdempotencyKey,
    ) -> bool:
        """Mark the SLA breached (once) + enqueue ``sla.breached``."""
        ...


# ---------------------------------------------------------------------------
# Handler (S6 convention — returns classified ExecutionOutcome)
# ---------------------------------------------------------------------------


class SLAOverdueScanHandler:
    """``sla_overdue_scan`` execution handler — the backup SLA breach scan.

    System-wide work (O6): the scan is NOT org-scoped — candidates span all
    orgs; each candidate's org is resolved per-deal (I17) and org-less deals
    are skipped + audited. ``work.organization_id`` MUST be None; an
    org-scoped scan work is a caller bug (rejected).

    Stateless: constructed with port dependencies (reader / emitter / deal
    gateway / audit / clock) + bounded-batch config. The S6 runtime constructs
    handlers with ``reminder_service``/``escalation_service``/
    ``schedule_repository`` kwargs — the ``**_`` tolerance ignores them; P6b
    wires the production instance via ``handler_instances``.
    """

    def __init__(
        self,
        *,
        candidate_reader: SLAOverdueCandidateReader | None = None,
        breach_emitter: SLABreachEmitter | None = None,
        deal_gateway: DealGateway | None = None,
        audit_writer: AuditWriter | None = None,
        clock: Clock | None = None,
        batch_size: int = SCAN_BATCH_SIZE_DEFAULT,
        max_batches: int = SCAN_MAX_BATCHES_DEFAULT,
        **_: object,
    ) -> None:
        self._reader = candidate_reader
        self._emitter = breach_emitter
        self._deals = deal_gateway
        self._audit = audit_writer
        self._clock = clock or UTCClock()
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if max_batches < 1:
            raise ValueError("max_batches must be >= 1")
        self._batch_size = batch_size
        self._max_batches = max_batches

    # ------------------------------------------------------------------ #
    # ExecutionHandler                                                    #
    # ------------------------------------------------------------------ #

    async def execute(self, work: ExecutionWork, context: ExecutionContext) -> ExecutionOutcome:
        if work.organization_id is not None:
            # O6: the scan is approved system-wide work — never org-scoped.
            raise HandlerFailure(
                classification=FailureClassification.ORGANIZATION_MISMATCH,
                error_code="SLA_SCAN_WORK_WITH_ORG",
                summary="sla_overdue_scan work must be system-wide (organization_id=None, O6)",
            )
        if self._reader is None or self._emitter is None or self._deals is None:
            raise HandlerFailure(
                classification=FailureClassification.PERMANENT_DEPENDENCY_REJECTION,
                error_code="SLA_SCAN_DEPS_NOT_WIRED",
                summary="SLA scan reader/emitter/deal gateway are not wired into the handler",
            )

        clock = context.clock or self._clock
        now = require_utc_aware(clock.now(), what="sla_scan_now")  # I18
        # I19: `due_date < now_utc.date()` ⇔ `now >= next_day_start_utc(due_date)`.
        before = now.astimezone(timezone.utc).date()

        cursor: SLAScanCursor | None = None
        scanned = emitted = no_deal = no_org = malformed = skipped = 0
        batches = 0

        for _ in range(self._max_batches):
            batches += 1
            page = await self._reader.find_overdue_candidates(
                before=before, limit=self._batch_size, cursor=cursor
            )
            malformed += page.malformed_skipped
            for cand in page.candidates:
                scanned += 1
                # I19 exact boundary — defense in depth (reader filters by date).
                if not SlaDeadline(cand.due_date).is_breached(now):
                    skipped += 1
                    continue
                # Distinguish completed/closed SLAs (belt-and-braces; the
                # reader already excludes breached/completed).
                if cand.status in ("breached", "completed"):
                    skipped += 1
                    continue

                deal = await self._deals.get_deal(cand.deal_id)
                if deal is None:
                    no_deal += 1
                    await self._audit_entry(
                        AUDIT_SKIP_NO_DEAL,
                        cand,
                        details={"reason": "canonical_deal_missing"},
                    )
                    continue
                if deal.organization_id is None:
                    # O2 (plan §11.2): org-less deal → skip + audit; no work.
                    no_org += 1
                    await self._audit_entry(
                        AUDIT_SKIP_NO_ORG,
                        cand,
                        details={"reason": "org_less_deal"},
                    )
                    continue

                # Semantic occurrence key (deadline-inclusive, P6a §5): a
                # changed deadline is a NEW occurrence — never deduplicated
                # against the old one.
                occurrence_key = IdempotencyKey.sla_breach_occurrence(
                    cand.deal_id, cand.sla_type, cand.due_date
                )
                try:
                    emitted_flag = await self._emitter.emit_breach(
                        cand, occurrence_key=occurrence_key
                    )
                except Exception:
                    # Transient DB / SLA-gateway failure — propagate; the S6
                    # boundary (classify_failure) maps sqlalchemy/psycopg/
                    # aiosqlite errors to retryable TRANSIENT_DATABASE. The
                    # scan is idempotent: a retry re-runs it and the CAS
                    # status guard skips already-emitted SLAs.
                    raise
                if emitted_flag:
                    emitted += 1
                    await self._audit_entry(
                        AUDIT_BREACH_EMITTED,
                        cand,
                        details={"occurrence_key": occurrence_key.value},
                    )
                else:
                    # Concurrent/repeated breach — idempotent no-op.
                    skipped += 1

            if page.next_cursor is None:
                break
            cursor = page.next_cursor

        await self._audit_entry(
            AUDIT_SCAN_COMPLETED,
            None,
            details={
                "batches": batches,
                "scanned": scanned,
                "emitted": emitted,
                "skipped_no_deal": no_deal,
                "skipped_no_org": no_org,
                "skipped_malformed": malformed,
                "skipped_other": skipped,
            },
        )
        return ExecutionOutcome.succeeded()

    # ------------------------------------------------------------------ #
    # helpers                                                             #
    # ------------------------------------------------------------------ #

    async def _audit_entry(
        self,
        event_name: str,
        candidate: SLAScanCandidate | None,
        *,
        details: dict | None,
    ) -> None:
        if self._audit is None:
            return
        entry = AuditEntry(
            event_name=event_name,
            occurred_at=require_utc_aware(self._clock.now(), what="occurred_at"),
            deal_id=candidate.deal_id if candidate is not None else None,
            organization_id=None,
            details=details,
        )
        await self._audit.write(entry)
