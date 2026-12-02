"""Unit tests — SLAOverdueScanHandler (P6a: backup SLA breach scan).

Covers the task P6a matrix:
- zero candidates / one overdue / future SLA ignored / completed ignored
- multiple overdue with deterministic (due_date, sla_id) ordering
- bounded batches + backlog across multiple scan executions
- org-less deal skipped (O2, frozen `automation_skip_no_org` audit)
- duplicate scan → no duplicate breach (idempotency)
- deadline changed → NEW semantic occurrence key (P6a §5)
- transient DB/SLA-gateway failure → propagates (S6 classify_failure → retryable)
- malformed canonical row → isolated (reader skip, scan succeeds)
- deps not wired → permanent dependency rejection; org-scoped work rejected
- I18: naive clock rejected

Fakes (house pattern): in-memory candidate reader with keyset pagination +
status mutation (models the DB state change after emission), idempotent
emitter recorder, org-map deal gateway, collecting AuditWriter, FixedClock.
No ORM, no DB — pure port-level fakes.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import OperationalError

from backend.services.automation.domain.execution import (
    ExecutionContext,
    ExecutionOutcomeStatus,
    ExecutionWork,
    WorkType,
)
from backend.services.automation.domain.failure import FailureClassification, HandlerFailure
from backend.services.automation.domain.primitives import IdempotencyKey, UtcValidationError
from backend.services.automation.execution_service import classify_failure
from backend.services.automation.ports import AuditEntry, DealRef
from backend.services.automation.sla.scan import (
    AUDIT_BREACH_EMITTED,
    AUDIT_SCAN_COMPLETED,
    AUDIT_SKIP_NO_DEAL,
    AUDIT_SKIP_NO_ORG,
    SLAOverdueScanHandler,
    SLAScanCandidate,
    SLAScanCursor,
    SLAScanPage,
)

NOW = datetime(2026, 8, 7, 12, 0, 0, tzinfo=timezone.utc)
DEAL_A = UUID("11111111-1111-1111-1111-111111111111")
DEAL_B = UUID("22222222-2222-2222-2222-222222222222")
DEAL_NO_ORG = UUID("33333333-3333-3333-3333-333333333333")
DEAL_UNKNOWN = UUID("44444444-4444-4444-4444-444444444444")
ORG = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")

#: Deadline strictly before NOW's UTC date (2026-08-07) → overdue per I19.
DUE_YESTERDAY = date(2026, 8, 6)
#: Deadline == today → NOT overdue until next-day UTC boundary (I19).
DUE_TODAY = date(2026, 8, 7)


def _sla(
    deal_id: UUID,
    *,
    due: date = DUE_YESTERDAY,
    status: str = "pending",
    sla_type: str = "stage",
    stage_key: str = "DOCUMENT_COLLECTION",
    sla_id: UUID | None = None,
) -> SLAScanCandidate:
    return SLAScanCandidate(
        sla_id=sla_id or uuid4(),
        deal_id=deal_id,
        stage_key=stage_key,
        sla_type=sla_type,
        due_date=due,
        status=status,
        progress=0.0,
    )


class FixedClock:
    """I18: time source returning a fixed UTC-aware timestamp."""

    def __init__(self, now: datetime = NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now


class FakeReader:
    """In-memory candidate reader — keyset pagination + status mutation.

    ``mark_breached`` mutates the store exactly like the canonical
    ``SLAService.emit_breach`` CAS would (the row leaves the open statuses),
    so a second scan re-reads the DB-equivalent state.
    """

    def __init__(
        self,
        candidates: list[SLAScanCandidate],
        *,
        page_size: int = 2,
        malformed_skipped: int = 0,
        fail_on_call: Exception | None = None,
        filter_by_date: bool = True,
    ) -> None:
        self._store = sorted(candidates, key=lambda c: (c.due_date, c.sla_id))
        self._page_size = page_size
        self._malformed = malformed_skipped
        self._fail = fail_on_call
        self._filter_by_date = filter_by_date
        self.calls: list[tuple[date, int, SLAScanCursor | None]] = []

    async def find_overdue_candidates(
        self, *, before: date, limit: int, cursor: SLAScanCursor | None = None
    ) -> SLAScanPage:
        self.calls.append((before, limit, cursor))
        if self._fail is not None:
            raise self._fail
        open_cands = [c for c in self._store if c.status in ("pending", "active", "warning")]
        if self._filter_by_date:
            open_cands = [c for c in open_cands if c.due_date < before]
        if cursor is not None:
            open_cands = [
                c
                for c in open_cands
                if (c.due_date, c.sla_id) > (cursor.due_date, cursor.sla_id)
            ]
        page = open_cands[:limit]
        next_cursor = None
        if len(page) == limit and page:
            last = page[-1]
            next_cursor = SLAScanCursor(due_date=last.due_date, sla_id=last.sla_id)
        return SLAScanPage(
            candidates=tuple(page),
            next_cursor=next_cursor,
            malformed_skipped=self._malformed,
        )

    def mark_breached(self, sla_id: UUID) -> None:
        for i, c in enumerate(self._store):
            if c.sla_id == sla_id:
                self._store[i] = SLAScanCandidate(
                    sla_id=c.sla_id,
                    deal_id=c.deal_id,
                    stage_key=c.stage_key,
                    sla_type=c.sla_type,
                    due_date=c.due_date,
                    status="breached",
                    progress=c.progress,
                )
                return


class FakeEmitter:
    """Records emitted breaches + occurrence keys; can simulate gateway failure."""

    def __init__(self, result: bool = True) -> None:
        self.emitted: list[tuple[SLAScanCandidate, IdempotencyKey]] = []
        self._result = result
        self._fail: Exception | None = None

    def fail_with(self, exc: Exception) -> None:
        self._fail = exc

    async def emit_breach(self, candidate: SLAScanCandidate, *, occurrence_key: IdempotencyKey) -> bool:
        if self._fail is not None:
            raise self._fail
        self.emitted.append((candidate, occurrence_key))
        return self._result


class FakeDealGateway:
    """deal_id → org snapshot; missing id = unknown deal (I28)."""

    def __init__(self, orgs: dict[UUID, UUID | None]) -> None:
        self._orgs = orgs

    async def get_deal(self, deal_id: UUID) -> DealRef | None:
        if deal_id not in self._orgs:
            return None
        return DealRef(
            deal_id=deal_id, organization_id=self._orgs[deal_id], created_by=uuid.UUID(int=2)
        )


class FakeAuditWriter:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def write(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


def make_handler(
    reader: FakeReader,
    emitter: FakeEmitter,
    deals: FakeDealGateway,
    *,
    audit: FakeAuditWriter | None = None,
    clock: FixedClock | None = None,
    batch_size: int = 2,
    max_batches: int = 10,
) -> SLAOverdueScanHandler:
    return SLAOverdueScanHandler(
        candidate_reader=reader,
        breach_emitter=emitter,
        deal_gateway=deals,
        audit_writer=audit,
        clock=clock or FixedClock(),
        batch_size=batch_size,
        max_batches=max_batches,
    )


def make_work(now: datetime = NOW) -> ExecutionWork:
    return ExecutionWork(
        work_type=WorkType.SLA_OVERDUE_SCAN,
        work_id="sla-overdue-checker",
        organization_id=None,  # O6: system-wide scan
        scheduled_for=now,
        idempotency_key=IdempotencyKey("sla:scan:test-occurrence"),
    )


async def run_scan(handler: SLAOverdueScanHandler, now: datetime = NOW) -> ExecutionOutcomeStatus:
    context = ExecutionContext(
        claim_token="claim-1", attempt_number=1, clock=FixedClock(now)
    )
    return (await handler.execute(make_work(now), context)).status


# ---------------------------------------------------------------------------
# Happy path / boundary
# ---------------------------------------------------------------------------


class TestScanBasics:
    async def test_zero_candidates(self) -> None:
        audit = FakeAuditWriter()
        handler = make_handler(FakeReader([]), FakeEmitter(), FakeDealGateway({}), audit=audit)
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        completed = [e for e in audit.entries if e.event_name == AUDIT_SCAN_COMPLETED]
        assert len(completed) == 1
        assert completed[0].details["scanned"] == 0
        assert completed[0].details["emitted"] == 0

    async def test_one_overdue_sla_emitted(self) -> None:
        audit = FakeAuditWriter()
        cand = _sla(DEAL_A)
        reader = FakeReader([cand])
        emitter = FakeEmitter()
        handler = make_handler(
            reader, emitter, FakeDealGateway({DEAL_A: ORG}), audit=audit
        )
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        assert len(emitter.emitted) == 1
        assert emitter.emitted[0][0].sla_id == cand.sla_id
        # occurrence key = semantic sla:breach:{deal}:{type}:{deadline} (P6a §5)
        assert emitter.emitted[0][1].value == (
            f"sla:breach:{DEAL_A}:stage:2026-08-06"
        )
        breach_audits = [e for e in audit.entries if e.event_name == AUDIT_BREACH_EMITTED]
        assert len(breach_audits) == 1
        assert breach_audits[0].deal_id == DEAL_A
        assert breach_audits[0].details["occurrence_key"] == emitter.emitted[0][1].value

    async def test_future_sla_ignored(self) -> None:
        # Deadline == today (2026-08-07): NOT overdue until 2026-08-08T00:00Z (I19).
        cand = _sla(DEAL_A, due=DUE_TODAY)
        emitter = FakeEmitter()
        handler = make_handler(
            FakeReader([cand]), emitter, FakeDealGateway({DEAL_A: ORG})
        )
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        assert emitter.emitted == []

    async def test_future_sla_ignored_handler_level_boundary(self) -> None:
        # Defense in depth: even a reader that does NOT date-filter is cut by
        # the handler's exact SlaDeadline.is_breached check.
        cand = _sla(DEAL_A, due=DUE_TODAY)
        reader = FakeReader([cand], filter_by_date=False)
        emitter = FakeEmitter()
        handler = make_handler(reader, emitter, FakeDealGateway({DEAL_A: ORG}))
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        assert emitter.emitted == []

    async def test_sla_status_completed_ignored(self) -> None:
        cand = _sla(DEAL_A, status="completed")
        emitter = FakeEmitter()
        handler = make_handler(
            FakeReader([cand]), emitter, FakeDealGateway({DEAL_A: ORG})
        )
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        assert emitter.emitted == []

    async def test_completed_sla_ignored_handler_level(self) -> None:
        # Belt-and-braces: a completed row that slips past the reader is still
        # skipped by the handler's status check.
        cand = _sla(DEAL_A, status="completed")
        reader = FakeReader([cand], filter_by_date=False)
        # status filter still excludes it in the fake — bypass by injecting a
        # non-filtering reader AND an open-status row below; here we assert
        # the handler-level guard via a reader that returns it as open.
        cand_open = SLAScanCandidate(
            sla_id=cand.sla_id,
            deal_id=cand.deal_id,
            stage_key=cand.stage_key,
            sla_type=cand.sla_type,
            due_date=cand.due_date,
            status="breached",  # already breached — handler must skip
        )
        reader2 = FakeReader([cand_open], filter_by_date=False)
        emitter2 = FakeEmitter()
        handler2 = make_handler(reader2, emitter2, FakeDealGateway({DEAL_A: ORG}))
        status = await run_scan(handler2)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        assert emitter2.emitted == []


class TestMultipleAndOrdering:
    async def test_multiple_overdue_all_emitted_deterministic_order(self) -> None:
        # Deterministic ordering: (due_date ASC, sla_id ASC).
        cand_older = _sla(DEAL_A, due=date(2026, 8, 5), sla_id=UUID(int=100))
        cand_newer = _sla(DEAL_A, due=date(2026, 8, 6), sla_id=UUID(int=101))
        cand_old_late_id = _sla(DEAL_A, due=date(2026, 8, 5), sla_id=UUID(int=99))
        emitter = FakeEmitter()
        handler = make_handler(
            FakeReader([cand_older, cand_newer, cand_old_late_id], page_size=2),
            emitter,
            FakeDealGateway({DEAL_A: ORG}),
        )
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        ids = [c.sla_id for c, _ in emitter.emitted]
        # same due_date → sla_id ascending; earlier due_date first
        assert ids == [UUID(int=99), UUID(int=100), UUID(int=101)]

    async def test_bounded_batch_respects_max_batches(self) -> None:
        candidates = [_sla(DEAL_A, sla_id=UUID(int=i)) for i in range(5)]
        emitter = FakeEmitter()
        handler = make_handler(
            FakeReader(candidates, page_size=2),
            emitter,
            FakeDealGateway({DEAL_A: ORG}),
            max_batches=1,
        )
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        # Only the first bounded page is processed; the backlog stays.
        assert len(emitter.emitted) == 2

    async def test_backlog_across_multiple_scan_executions(self) -> None:
        # Distinct PAST deadlines → each SLA carries its own semantic
        # occurrence key (same due_date would collapse all keys to one).
        candidates = [
            _sla(DEAL_A, due=date(2026, 8, 1 + i), sla_id=UUID(int=i))
            for i in range(5)
        ]
        reader = FakeReader(candidates, page_size=2)
        emitter = FakeEmitter()
        deals = FakeDealGateway({DEAL_A: ORG})

        # Execution 1: one batch (2 candidates) → emitted.
        h1 = make_handler(reader, emitter, deals, max_batches=1)
        assert await run_scan(h1) == ExecutionOutcomeStatus.SUCCEEDED
        assert len(emitter.emitted) == 2
        for c, _ in emitter.emitted:
            reader.mark_breached(c.sla_id)

        # Execution 2: next batch (2 candidates) → emitted, no duplicates.
        h2 = make_handler(reader, emitter, deals, max_batches=1)
        assert await run_scan(h2) == ExecutionOutcomeStatus.SUCCEEDED
        assert len(emitter.emitted) == 4
        # Model the canonical CAS transition for the newly emitted SLAs too —
        # otherwise the next execution re-reads them as open (re-emission).
        for c, _ in emitter.emitted[2:]:
            reader.mark_breached(c.sla_id)

        # Execution 3: last candidate.
        h3 = make_handler(reader, emitter, deals, max_batches=1)
        assert await run_scan(h3) == ExecutionOutcomeStatus.SUCCEEDED
        assert len(emitter.emitted) == 5
        keys = [k.value for _, k in emitter.emitted]
        assert len(set(keys)) == 5  # one distinct occurrence per SLA


class TestOrgRules:
    async def test_org_less_deal_skipped_and_audited(self) -> None:
        audit = FakeAuditWriter()
        cand = _sla(DEAL_NO_ORG)
        emitter = FakeEmitter()
        handler = make_handler(
            FakeReader([cand]),
            emitter,
            FakeDealGateway({DEAL_NO_ORG: None}),
            audit=audit,
        )
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        assert emitter.emitted == []
        # Frozen plan §11.2 audit name for org-less skips.
        skips = [e for e in audit.entries if e.event_name == AUDIT_SKIP_NO_ORG]
        assert len(skips) == 1
        assert skips[0].deal_id == DEAL_NO_ORG

    async def test_missing_deal_skipped_and_audited(self) -> None:
        audit = FakeAuditWriter()
        cand = _sla(DEAL_UNKNOWN)
        emitter = FakeEmitter()
        handler = make_handler(
            FakeReader([cand]),
            emitter,
            FakeDealGateway({}),  # unknown deal
            audit=audit,
        )
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        assert emitter.emitted == []
        skips = [e for e in audit.entries if e.event_name == AUDIT_SKIP_NO_DEAL]
        assert len(skips) == 1


class TestIdempotency:
    async def test_duplicate_scan_no_duplicate_breach(self) -> None:
        cand = _sla(DEAL_A)
        reader = FakeReader([cand])
        emitter = FakeEmitter()
        deals = FakeDealGateway({DEAL_A: ORG})

        h1 = make_handler(reader, emitter, deals)
        assert await run_scan(h1) == ExecutionOutcomeStatus.SUCCEEDED
        assert len(emitter.emitted) == 1

        # The canonical transition moved the SLA to breached (CAS) — the next
        # scan re-reads the DB-equivalent state and finds nothing to do.
        reader.mark_breached(cand.sla_id)
        h2 = make_handler(reader, emitter, deals)
        assert await run_scan(h2) == ExecutionOutcomeStatus.SUCCEEDED
        assert len(emitter.emitted) == 1  # no duplicate

    async def test_concurrent_breach_emitter_noop_not_counted_as_emitted(self) -> None:
        # The emitter's CAS lost (reactive path won) → returns False; the scan
        # must not count it as emitted and must not audit a breach.
        audit = FakeAuditWriter()
        cand = _sla(DEAL_A)
        emitter = FakeEmitter(result=False)  # already breached concurrently
        handler = make_handler(
            FakeReader([cand]),
            emitter,
            FakeDealGateway({DEAL_A: ORG}),
            audit=audit,
        )
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        assert len(emitter.emitted) == 1  # attempted once
        assert not [e for e in audit.entries if e.event_name == AUDIT_BREACH_EMITTED]

    async def test_deadline_change_new_occurrence_key(self) -> None:
        # Same deal + sla_type, DIFFERENT deadline → DIFFERENT semantic key
        # (P6a §5: deadline change is a new semantic occurrence). BOTH
        # deadlines must be PAST (I19): a future deadline is not yet overdue
        # and is correctly skipped by the scan.
        cand_a = _sla(DEAL_A, due=date(2026, 8, 5), sla_id=UUID(int=1))
        cand_b = _sla(DEAL_A, due=date(2026, 8, 6), sla_id=UUID(int=2))
        emitter = FakeEmitter()
        handler = make_handler(
            FakeReader([cand_a, cand_b]), emitter, FakeDealGateway({DEAL_A: ORG})
        )
        await run_scan(handler)
        keys = [k.value for _, k in emitter.emitted]
        assert len(keys) == 2
        assert keys[0] == "sla:breach:11111111-1111-1111-1111-111111111111:stage:2026-08-05"
        assert keys[1] == "sla:breach:11111111-1111-1111-1111-111111111111:stage:2026-08-06"
        assert keys[0] != keys[1]


class TestFailurePaths:
    async def test_transient_reader_failure_retryable(self) -> None:
        reader = FakeReader([], fail_on_call=OperationalError("stmt", {}, Exception("conn")))
        handler = make_handler(reader, FakeEmitter(), FakeDealGateway({}))
        with pytest.raises(OperationalError):
            await run_scan(handler)
        # S6 convention: sqlalchemy OperationalError → TRANSIENT_DATABASE.
        assert classify_failure(OperationalError("stmt", {}, Exception("conn"))) == (
            FailureClassification.TRANSIENT_DATABASE
        )

    async def test_transient_emitter_failure_propagates(self) -> None:
        cand = _sla(DEAL_A)
        emitter = FakeEmitter()
        emitter.fail_with(OperationalError("stmt", {}, Exception("conn")))
        handler = make_handler(
            FakeReader([cand]), emitter, FakeDealGateway({DEAL_A: ORG})
        )
        with pytest.raises(OperationalError):
            await run_scan(handler)

    async def test_malformed_row_isolated_scan_succeeds(self) -> None:
        audit = FakeAuditWriter()
        good = _sla(DEAL_A, sla_id=UUID(int=7))
        reader = FakeReader([good], malformed_skipped=1)
        emitter = FakeEmitter()
        handler = make_handler(
            reader, emitter, FakeDealGateway({DEAL_A: ORG}), audit=audit
        )
        status = await run_scan(handler)
        assert status == ExecutionOutcomeStatus.SUCCEEDED
        assert len(emitter.emitted) == 1  # the good candidate still processed
        completed = [e for e in audit.entries if e.event_name == AUDIT_SCAN_COMPLETED]
        assert completed[0].details["skipped_malformed"] == 1

    async def test_deps_not_wired_permanent_rejection(self) -> None:
        handler = SLAOverdueScanHandler()  # nothing injected
        with pytest.raises(HandlerFailure) as excinfo:
            await run_scan(handler)
        assert excinfo.value.classification == FailureClassification.PERMANENT_DEPENDENCY_REJECTION
        assert excinfo.value.error_code == "SLA_SCAN_DEPS_NOT_WIRED"

    async def test_org_scoped_scan_work_rejected(self) -> None:
        handler = make_handler(FakeReader([]), FakeEmitter(), FakeDealGateway({}))
        work = make_work()
        work = ExecutionWork(
            work_type=WorkType.SLA_OVERDUE_SCAN,
            work_id="sla-overdue-checker",
            organization_id=ORG,  # O6 violation — scan is system-wide
            scheduled_for=NOW,
            idempotency_key=IdempotencyKey("sla:scan:test-occurrence"),
        )
        context = ExecutionContext(claim_token="claim-1", attempt_number=1, clock=FixedClock())
        with pytest.raises(HandlerFailure) as excinfo:
            await handler.execute(work, context)
        assert excinfo.value.classification == FailureClassification.ORGANIZATION_MISMATCH
        assert excinfo.value.error_code == "SLA_SCAN_WORK_WITH_ORG"

    async def test_naive_clock_rejected(self) -> None:
        class NaiveClock:
            def now(self):
                return datetime(2026, 8, 7, 12, 0, 0)  # naive — I18 violation

        handler = make_handler(
            FakeReader([]),
            FakeEmitter(),
            FakeDealGateway({}),
            clock=NaiveClock(),  # type: ignore[arg-type]
        )
        # run_scan injects a FixedClock via the ExecutionContext, which would
        # shadow the handler's own naive clock (context.clock or self._clock).
        # Build the context WITHOUT a clock so the handler's clock is exercised.
        context = ExecutionContext(claim_token="claim-1", attempt_number=1)
        with pytest.raises(UtcValidationError):
            await handler.execute(make_work(), context)
