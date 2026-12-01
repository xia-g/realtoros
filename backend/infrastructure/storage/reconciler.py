"""Orphan reconciler runtime — FD-04 / P3b (DRY-RUN ONLY).

WHAT THIS IS
------------
An out-of-band runtime that reconciles S3 objects that were PUT successfully
but whose canonical ``public.document_intake`` record was never committed
(FD-03: no 2PC — a DB commit failure after a successful PUT leaves an ORPHAN
CANDIDATE object). It scans the canonical S3 store (bounded, per-tenant,
paged via ``ObjectStoragePort.list_objects`` — P3a), HEADs each object for its
upload metadata (``document-id`` / ``organization-id`` / ``checksum-sha256``,
P3b), cross-checks the canonical DB record, and classifies:

* CANDIDATE — object age >= ``ORPHAN_GRACE_PERIOD`` (24h) AND required
  metadata valid AND NO canonical ``document_intake`` row (by ``storage_key``
  with ``storage_provider='s3'`` OR by ``document_id`` from metadata).
* ELIGIBLE  — candidate whose age >= ``ORPHAN_ELIGIBLE_PERIOD`` (7d), i.e.
  hard-delete eligible.

DEPLOYMENT POSTURE (P3b acceptance, user-mandated)
---------------------------------------------------
* DRY-RUN ONLY: ``dry_run=True`` is the default and ``hard_delete_enabled``
  defaults to ``False``. In dry-run the reconciler performs ZERO mutations —
  no deletes, no markers, no metadata writes — it only CLASSIFIES and logs
  decisions to the structured audit log. ``deleted_total`` is never
  incremented in dry-run.
* Hard delete is DISABLED. The gated delete path exists so its semantics are
  concrete and testable, but it is dead by configuration in P3b/P3c (P3c
  proves DRY-RUN zero mutation and the version-aware semantics against real
  MinIO + PostgreSQL; a later slice enables hard delete). A ``ValueError`` is
  raised if ``hard_delete_enabled=True`` is combined with ``dry_run=True``
  (contradictory safe defaults — fail-closed).

FAIL-CLOSED CLASSIFICATION (never classify from unknown state)
-------------------------------------------------------------
An object is NEVER classified as an orphan candidate because of:
* a temporary DB outage / DB query failure — a failed cross-check raises
  ``ReconcilerDBError`` and ABORTS the whole org scan (``errors_total++``,
  no delete decisions for that org);
* a storage listing / HEAD failure that puts scan completeness in doubt
  (``StorageUnavailable``) — aborts the org, ``errors_total++``;
* a malformed / incomplete reconciliation run — a run that aborted an org is
  reported as ``partial``/``failed`` and ``last_success_timestamp`` is NOT
  advanced;
* normal FD-11 lifecycle — a ``document_intake`` row exists in ANY status
  (UPLOADED..ARCHIVED/REJECTED). Logical deletion (FD-11) keeps the row, so
  archived / logically-deleted documents are NEVER orphan candidates; their
  physical deletion is the FD-11 cleanup worker's job, NOT this reconciler's.

Fail-closed scope decision (per P3b): errors abort at ORG granularity —
classifications already made for earlier objects of the same org remain valid
(each was made immediately after ITS OWN successful DB cross-check), but no
NEW decisions are made for that org after the error. The run continues with
the next org (bounded, restart-safe). In dry-run nothing is ever deleted, so
an abort has zero destructive consequence.

CANONICAL METRICS (P3b decision (д): the ONE canonical set)
----------------------------------------------------------
``scan_total`` / ``candidate_total`` / ``eligible_total`` / ``deleted_total`` /
``errors_total`` (counters) and ``last_success_timestamp`` (gauge) — defined
below as ``ORPHAN_*_TOTAL`` / ``ORPHAN_LAST_SUCCESS_TIMESTAMP``. Aggregated
in-memory by ``OrphanMetrics`` (pattern: ``AutomationMetrics``), NO label
dimensions — org/document/object-key/user ids are BANNED in metric labels.
The legacy test-only names (``storage_orphan_created_total`` /
``storage_orphan_cleanup_total`` in ``test_s3_06_e2e_failure.py``) will be
consolidated to this canonical set in a later slice (07G/07R) — NOT in P3b.
Audit LOGS (structlog) may carry org_id / key / document_id for diagnostics
(they are not metrics); credentials and the DSN are never logged.

RESTART-SAFE / IDEMPOTENT
-------------------------
The reconciler keeps NO state between runs (metrics counters are cumulative
by design; only ``last_success_timestamp`` is a gauge). Every run is a fresh
bounded scan: repeated runs over the same S3+DB state yield identical
classifications, and a crash mid-run leaves nothing to clean up — the next
run simply re-scans.

VERSION-AWARE DELETE SEMANTICS (documented; NOT executed in P3b/P3c)
--------------------------------------------------------------------
When hard delete is enabled (a later slice — NOT P3c, which stays DRY-RUN
ONLY; the P3c integration tests prove the dry-run half of this contract
against real MinIO), the reconciler calls
``ObjectStoragePort.delete`` — the raw ``delete_object`` primitive. Under a
versioned bucket this places a DELETE MARKER on the current version and does
NOT destroy historical versions; a full physical purge of an orphan would
require ``list_object_versions`` + ``delete_objects`` with ``VersionId`` per
version, which is NOT implemented here (retention is FD-11's concern). P3b
documents this semantics and P3c tests it (dry-run) against real MinIO — the
delete path is disabled.

CLI ENTRY POINT
---------------
``python -m backend.infrastructure.storage.reconciler --dry-run [--org ORG ...]``
-- dry-run is the default; ``--org`` (repeatable) scopes the scan, otherwise
ALL orgs known to ``document_intake`` (``storage_provider='s3'``) are scanned.
The CLI does NOT expose hard delete in P3b.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import structlog

from backend.application.storage.errors import (
    ObjectNotFound,
    StorageError,
    StorageUnavailable,
)
from backend.application.storage.port import ObjectStoragePort
from backend.application.storage.reference import StorageObjectSummary, StorageReference

logger = structlog.get_logger(__name__)

__all__ = [
    "ORPHAN_GRACE_PERIOD",
    "ORPHAN_ELIGIBLE_PERIOD",
    "ORPHAN_REQUIRED_METADATA",
    "ORPHAN_SCAN_TOTAL",
    "ORPHAN_CANDIDATE_TOTAL",
    "ORPHAN_ELIGIBLE_TOTAL",
    "ORPHAN_DELETED_TOTAL",
    "ORPHAN_ERRORS_TOTAL",
    "ORPHAN_LAST_SUCCESS_TIMESTAMP",
    "OrphanMetrics",
    "ReconcilerError",
    "ReconcilerDBError",
    "DocumentIntakeChecker",
    "OrphanRunResult",
    "OrphanReconciler",
    "build_parser",
    "main",
]

# ── policy constants (P3b acceptance) ──────────────────────────────────────

#: Candidate threshold: an object younger than this is never a candidate
#: (it may still be inside the FD-03 in-flight window).
ORPHAN_GRACE_PERIOD: timedelta = timedelta(hours=24)

#: Hard-delete eligibility threshold: a candidate older than this is eligible.
ORPHAN_ELIGIBLE_PERIOD: timedelta = timedelta(days=7)

#: Required upload metadata (FD-04; provider-safe keys as written on PUT —
#: S3 stores them under ``x-amz-meta-*``).
ORPHAN_REQUIRED_METADATA: tuple[str, ...] = (
    "document-id",
    "organization-id",
    "checksum-sha256",
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


# ── canonical metric names (P3b decision (д)) ──────────────────────────────
# One canonical set for the whole P3 program. No label dimensions: org /
# document / object-key / user ids are BANNED in metric labels.
ORPHAN_SCAN_TOTAL = "storage_orphan_scan_total"
ORPHAN_CANDIDATE_TOTAL = "storage_orphan_candidate_total"
ORPHAN_ELIGIBLE_TOTAL = "storage_orphan_eligible_total"
ORPHAN_DELETED_TOTAL = "storage_orphan_deleted_total"
ORPHAN_ERRORS_TOTAL = "storage_orphan_errors_total"
ORPHAN_LAST_SUCCESS_TIMESTAMP = "storage_orphan_last_success_timestamp"


class OrphanMetrics:
    """Thread-safe in-memory canonical orphan metrics (no labels).

    Pattern copy of ``AutomationMetrics`` (services/automation/observability.py):
    a plain counters+gauges aggregator that a Prometheus exporter can replace
    later without touching the reconciler. Deliberately label-less — the
    P3 acceptance forbids org/document/key/user ids in metric labels.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._counters: dict[str, int] = {}
        self._gauges: dict[str, float] = {}

    # ── recording ──────────────────────────────────────────────────────────

    def increment(self, name: str, value: int = 1) -> None:
        """Increment a counter (no label dimensions by construction)."""
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + value

    def set_gauge(self, name: str, value: float) -> None:
        """Set a gauge (latest value wins)."""
        with self._lock:
            self._gauges[name] = value

    # ── canonical convenience accessors ────────────────────────────────────

    def increment_scan(self, value: int = 1) -> None:
        self.increment(ORPHAN_SCAN_TOTAL, value)

    def increment_candidate(self, value: int = 1) -> None:
        self.increment(ORPHAN_CANDIDATE_TOTAL, value)

    def increment_eligible(self, value: int = 1) -> None:
        self.increment(ORPHAN_ELIGIBLE_TOTAL, value)

    def increment_deleted(self, value: int = 1) -> None:
        self.increment(ORPHAN_DELETED_TOTAL, value)

    def increment_errors(self, value: int = 1) -> None:
        self.increment(ORPHAN_ERRORS_TOTAL, value)

    def set_last_success(self, timestamp: float) -> None:
        self.set_gauge(ORPHAN_LAST_SUCCESS_TIMESTAMP, timestamp)

    # ── reads ──────────────────────────────────────────────────────────────

    def counter(self, name: str) -> int:
        with self._lock:
            return self._counters.get(name, 0)

    def gauge(self, name: str) -> float:
        with self._lock:
            return self._gauges.get(name, 0.0)

    @property
    def scan_total(self) -> int:
        return self.counter(ORPHAN_SCAN_TOTAL)

    @property
    def candidate_total(self) -> int:
        return self.counter(ORPHAN_CANDIDATE_TOTAL)

    @property
    def eligible_total(self) -> int:
        return self.counter(ORPHAN_ELIGIBLE_TOTAL)

    @property
    def deleted_total(self) -> int:
        return self.counter(ORPHAN_DELETED_TOTAL)

    @property
    def errors_total(self) -> int:
        return self.counter(ORPHAN_ERRORS_TOTAL)

    @property
    def last_success_timestamp(self) -> float:
        return self.gauge(ORPHAN_LAST_SUCCESS_TIMESTAMP)

    def snapshot(self) -> dict[str, Any]:
        """Full in-memory snapshot (internal observability, NOT a public API)."""
        with self._lock:
            return {
                "counters": dict(self._counters),
                "gauges": dict(self._gauges),
            }


# ── module errors ──────────────────────────────────────────────────────────


class ReconcilerError(Exception):
    """Base reconciler error."""


class ReconcilerDBError(ReconcilerError):
    """Canonical DB cross-check failed (fail-closed: no classification)."""


# ── canonical DB cross-check (existing repo DB path: sync psycopg2) ────────


class DocumentIntakeChecker:
    """Fail-closed existence cross-check against ``public.document_intake``.

    Uses the SAME database access path as the rest of the repo — synchronous
    ``psycopg2`` against ``DATABASE_SYNC_URL`` (see ``DocumentRepository`` in
    ``backend/services/document_lifecycle.py``). No second DB approach, no
    asyncpg, no new credentials. When called from async code the caller runs
    it via ``asyncio.to_thread``.

    ``record_exists`` returns True when ANY canonical row matches the object
    by its canonical ``storage_key`` (``storage_provider='s3'``) OR by the
    ``document_id`` carried in the object's upload metadata. A row in ANY
    status (UPLOADED .. ARCHIVED/REJECTED) counts as "exists": FD-11 logical
    deletion keeps the row, so archived / logically-deleted documents are
    NEVER orphan candidates. Only a COMPLETE absence of a matching row makes
    the object an orphan candidate.

    Fail-closed: ANY connection/query failure raises ``ReconcilerDBError`` —
    a classification decision is never made from an unknown DB state. The DSN
    is never logged.
    """

    def __init__(
        self,
        dsn: str,
        *,
        connect_timeout: int = 5,
        statement_timeout_ms: int = 10_000,
    ) -> None:
        self._dsn = dsn  # SECRET-bearing — never logged, never repr'd
        self._connect_timeout = connect_timeout
        self._statement_timeout_ms = statement_timeout_ms

    def __repr__(self) -> str:
        return "DocumentIntakeChecker(dsn=<masked>)"

    def record_exists(self, storage_key: str, document_id: str) -> bool:
        """True if a canonical ``document_intake`` row matches the object.

        Raises ``ReconcilerDBError`` on ANY DB failure (fail-closed).
        """
        try:
            import psycopg2

            conn = psycopg2.connect(
                self._dsn,
                connect_timeout=int(self._connect_timeout),
                options=f"-c statement_timeout={self._statement_timeout_ms}",
            )
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT 1 FROM public.document_intake "
                        "WHERE (storage_provider = 's3' AND storage_key = %s) "
                        "OR document_id = %s "
                        "LIMIT 1",
                        (storage_key, document_id),
                    )
                    return cur.fetchone() is not None
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 — fail-closed must catch all
            raise ReconcilerDBError(
                f"document_intake cross-check failed: {type(exc).__name__}"
            ) from exc

    def resolve_all_org_ids(self) -> list[str]:
        """All org ids that own canonical S3 rows — the default scan scope.

        The DB is the authoritative org registry for the reconciler: only orgs
        that have ever committed an S3 document can own canonical S3 objects.
        (An org whose documents are ALL orphans never committed and is
        therefore unscannable by design — a documented P3b limitation; an
        explicit ``--org`` overrides the scope.)
        """
        try:
            import psycopg2

            conn = psycopg2.connect(
                self._dsn,
                connect_timeout=self._connect_timeout,
                options=f"-c statement_timeout={self._statement_timeout_ms}",
            )
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT DISTINCT organization_id FROM public.document_intake "
                        "WHERE storage_provider = 's3'"
                    )
                    return [str(row[0]) for row in cur.fetchall()]
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 — fail-closed must catch all
            raise ReconcilerDBError(
                f"document_intake org resolution failed: {type(exc).__name__}"
            ) from exc


# ── run result ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class OrphanRunResult:
    """Outcome of one reconciler run (also the CLI exit payload)."""

    run_id: str
    dry_run: bool
    hard_delete_enabled: bool
    org_ids: tuple[str, ...]
    scan_total: int = 0
    candidate_total: int = 0
    eligible_total: int = 0
    deleted_total: int = 0
    errors_total: int = 0
    #: Epoch seconds of the last fully-clean run (None if no clean run yet).
    last_success_timestamp: Optional[float] = None
    completed_at: str = ""
    status: str = "success"  # success | partial | failed

    @property
    def ok(self) -> bool:
        return self.status != "failed"


# ── the reconciler ─────────────────────────────────────────────────────────


class OrphanReconciler:
    """FD-04 orphan reconciler runtime — DRY-RUN ONLY by default (P3b).

    ``storage`` is any ``ObjectStoragePort`` implementation (the S3 adapter in
    production — the local adapter fails closed for list/head). ``db`` is the
    canonical ``document_intake`` cross-checker. ``metrics`` is the canonical
    in-memory aggregator (a fresh one is created when omitted).

    Safe defaults (P3b acceptance): ``dry_run=True`` (zero mutations),
    ``hard_delete_enabled=False`` (hard delete DISABLED). A combination of
    ``hard_delete_enabled=True`` with ``dry_run=True`` is contradictory and
    raises ``ValueError`` at construction.
    """

    def __init__(
        self,
        storage: ObjectStoragePort,
        db: DocumentIntakeChecker,
        metrics: Optional[OrphanMetrics] = None,
        *,
        dry_run: bool = True,
        hard_delete_enabled: bool = False,
        grace_period: timedelta = ORPHAN_GRACE_PERIOD,
        eligible_period: timedelta = ORPHAN_ELIGIBLE_PERIOD,
        now: Optional[Callable[[], datetime]] = None,
        page_size: int = 1000,
        bucket: Optional[str] = None,
    ) -> None:
        if hard_delete_enabled and dry_run:
            raise ValueError(
                "hard_delete_enabled=True requires dry_run=False "
                "(contradictory safe defaults — fail-closed)"
            )
        if hard_delete_enabled and not bucket:
            raise ValueError(
                "hard_delete_enabled=True requires a configured bucket "
                "(fail-closed: never delete without a target bucket)"
            )
        if page_size < 1:
            raise ValueError(f"page_size must be >= 1, got {page_size}")
        self._storage = storage
        self._db = db
        self._metrics = metrics or OrphanMetrics()
        self._dry_run = dry_run
        self._hard_delete_enabled = hard_delete_enabled
        self._grace_period = grace_period
        self._eligible_period = eligible_period
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._page_size = page_size
        self._bucket = bucket

    # ── public API ─────────────────────────────────────────────────────────

    async def run(
        self, org_ids: Sequence[str] | None = None
    ) -> OrphanRunResult:
        """Run one full reconciliation (bounded, restart-safe, idempotent).

        ``org_ids`` scopes the scan. ``None`` resolves the scope from the
        canonical DB (all orgs with S3 records). Each org is scanned
        page-by-page via ``list_objects`` (bounded memory). Fail-closed
        semantics per module docstring: an org aborted by a DB/storage error
        increments ``errors_total`` and produces no further decisions; a run
        with any aborted org is ``partial``/``failed`` and does NOT advance
        ``last_success_timestamp``.
        """
        run_id = uuid.uuid4().hex
        metrics = self._metrics

        if org_ids is None:
            try:
                scan_orgs = await asyncio.to_thread(self._db.resolve_all_org_ids)
            except ReconcilerDBError as exc:
                metrics.increment_errors()
                logger.error(
                    "storage_orphan_run_failed",
                    run_id=run_id,
                    reason="db_unavailable_org_resolution",
                    error=str(exc),
                    dry_run=self._dry_run,
                )
                return self._build_result(run_id, (), status="failed")
        else:
            scan_orgs = org_ids

        orgs: tuple[str, ...] = tuple(
            dict.fromkeys(str(o) for o in scan_orgs)
        )

        logger.info(
            "storage_orphan_scan_started",
            run_id=run_id,
            dry_run=self._dry_run,
            hard_delete_enabled=self._hard_delete_enabled,
            org_count=len(orgs),
            grace_hours=int(self._grace_period.total_seconds() // 3600),
            eligible_days=int(self._eligible_period.total_seconds() // 86400),
            page_size=self._page_size,
        )

        run_errors = 0
        for org_id in orgs:
            try:
                await self._scan_org(run_id, org_id)
            except ReconcilerDBError as exc:
                run_errors += 1
                metrics.increment_errors()
                logger.error(
                    "storage_orphan_run_failed",
                    run_id=run_id,
                    org_id=org_id,
                    reason="db_unavailable",
                    error=str(exc),
                )
            except StorageError as exc:
                run_errors += 1
                metrics.increment_errors()
                logger.error(
                    "storage_orphan_run_failed",
                    run_id=run_id,
                    org_id=org_id,
                    reason="storage_error",
                    error_type=type(exc).__name__,
                    error=str(exc),
                )
            except Exception as exc:  # noqa: BLE001 — fail-closed must catch all
                run_errors += 1
                metrics.increment_errors()
                logger.error(
                    "storage_orphan_run_failed",
                    run_id=run_id,
                    org_id=org_id,
                    reason="unexpected",
                    error_type=type(exc).__name__,
                )

        if run_errors == 0:
            status = "success"
            ts = time.time()
            metrics.set_last_success(ts)
            last_success = ts
        elif run_errors >= len(orgs) and orgs:
            status = "failed"
            last_success = (
                metrics.last_success_timestamp
                if metrics.last_success_timestamp
                else None
            )
        else:
            status = "partial"
            last_success = (
                metrics.last_success_timestamp
                if metrics.last_success_timestamp
                else None
            )

        result = self._build_result(
            run_id,
            orgs,
            status=status,
            last_success=last_success,
        )
        logger.info(
            "storage_orphan_run_completed",
            run_id=run_id,
            status=status,
            dry_run=self._dry_run,
            scan_total=metrics.scan_total,
            candidate_total=metrics.candidate_total,
            eligible_total=metrics.eligible_total,
            deleted_total=metrics.deleted_total,
            errors_total=metrics.errors_total,
            last_success_timestamp=last_success,
        )
        return result

    # ── internals ──────────────────────────────────────────────────────────

    def _build_result(
        self,
        run_id: str,
        orgs: tuple[str, ...],
        *,
        status: str,
        last_success: Optional[float] = None,
    ) -> OrphanRunResult:
        metrics = self._metrics
        return OrphanRunResult(
            run_id=run_id,
            dry_run=self._dry_run,
            hard_delete_enabled=self._hard_delete_enabled,
            org_ids=orgs,
            scan_total=metrics.scan_total,
            candidate_total=metrics.candidate_total,
            eligible_total=metrics.eligible_total,
            deleted_total=metrics.deleted_total,
            errors_total=metrics.errors_total,
            last_success_timestamp=last_success,
            completed_at=datetime.now(timezone.utc).isoformat(),
            status=status,
        )

    async def _scan_org(self, run_id: str, org_id: str) -> None:
        """Bounded page-by-page scan of ONE org (fail-closed on any error).

        Errors propagate to ``run`` which records ``errors_total`` and aborts
        this org — no delete decisions are made for an org whose scan is
        incomplete (module docstring, fail-closed scope decision).
        """
        scanned = candidates = eligible = deleted = 0
        async for page in self._storage.list_objects(
            org_id, page_size=self._page_size
        ):
            for summary in page:
                scanned += 1
                self._metrics.increment_scan()
                decision = await self._classify(run_id, org_id, summary)
                if decision == "candidate":
                    candidates += 1
                elif decision == "eligible":
                    candidates += 1
                    eligible += 1
                elif decision == "deleted":
                    candidates += 1
                    eligible += 1
                    deleted += 1

        logger.info(
            "storage_orphan_scan_completed",
            run_id=run_id,
            org_id=org_id,
            scanned=scanned,
            candidates=candidates,
            eligible=eligible,
            deleted=deleted,
        )

    async def _classify(
        self, run_id: str, org_id: str, summary: StorageObjectSummary
    ) -> str:
        """Classify ONE object: 'skipped' | 'candidate' | 'eligible' | 'deleted'.

        Fail-closed: never classifies from an unknown DB state, an unknown
        age, or invalid metadata. A head ``ObjectNotFound`` (object vanished
        between list and head) is a skip, NOT an error; a head
        ``StorageUnavailable`` or DB failure propagates (org aborted).
        """
        now = self._now()
        last_modified = summary.last_modified
        if last_modified is None:
            self._log_skip(run_id, org_id, summary, "missing_last_modified")
            return "skipped"
        if last_modified.tzinfo is None:
            # S3 timestamps are UTC; a naive timestamp is treated as UTC.
            last_modified = last_modified.replace(tzinfo=timezone.utc)
        age = now - last_modified
        if age < self._grace_period:
            # Too young — possibly still inside the FD-03 in-flight window.
            return "skipped"

        try:
            head = await self._storage.head_object(summary.key, org_id)
        except ObjectNotFound:
            self._log_skip(run_id, org_id, summary, "vanished_between_list_and_head")
            return "skipped"
        # StorageUnavailable / other errors propagate -> org aborted (fail-closed).

        meta = head.metadata or {}
        document_id = str(meta.get("document-id") or "").strip()
        meta_org = str(meta.get("organization-id") or "").strip()
        checksum = str(meta.get("checksum-sha256") or "").strip()
        metadata_valid = bool(
            document_id
            and meta_org == org_id
            and _SHA256_RE.match(checksum)
        )
        if not metadata_valid:
            self._log_skip(
                run_id,
                org_id,
                summary,
                "invalid_metadata",
                document_id=document_id or None,
                metadata_org=meta_org or None,
            )
            return "skipped"

        # Fail-closed canonical cross-check (raises ReconcilerDBError on any
        # DB failure -> org aborted, no classification from unknown DB state).
        exists = await asyncio.to_thread(
            self._db.record_exists, summary.key, document_id
        )
        if exists:
            # Canonical row present in ANY status (incl. ARCHIVED/REJECTED —
            # FD-11 logical deletion). NOT an orphan — physical cleanup of
            # logically-deleted documents is the FD-11 worker's job.
            self._log_skip(
                run_id, org_id, summary, "canonical_record_present",
                document_id=document_id,
            )
            return "skipped"

        self._metrics.increment_candidate()
        logger.info(
            "storage_orphan_candidate_found",
            run_id=run_id,
            org_id=org_id,
            key=summary.key,
            document_id=document_id,
            age_hours=round(age.total_seconds() / 3600, 1),
            dry_run=self._dry_run,
        )

        if age >= self._eligible_period:
            self._metrics.increment_eligible()
            would_delete = (not self._dry_run) and self._hard_delete_enabled
            logger.info(
                "storage_orphan_eligible_found",
                run_id=run_id,
                org_id=org_id,
                key=summary.key,
                document_id=document_id,
                age_days=round(age.total_seconds() / 86400, 1),
                dry_run=self._dry_run,
                hard_delete_enabled=self._hard_delete_enabled,
                would_delete=would_delete,
            )
            if would_delete:
                await self._hard_delete(run_id, org_id, summary, document_id)
                return "deleted"
            return "eligible"
        return "candidate"

    async def _hard_delete(
        self, run_id: str, org_id: str, summary: StorageObjectSummary,
        document_id: str,
    ) -> None:
        """Physically delete one eligible orphan (VERSION-AWARE, documented).

        P3b: DEAD CODE BY CONFIGURATION — ``hard_delete_enabled`` defaults to
        False and the P3b CLI does not expose it; no delete call can be issued
        in a P3b deployment (dry-run proves zero mutation).

        Semantics when enabled (later slice — NOT P3c): ``ObjectStoragePort.delete``
        is the raw ``delete_object`` primitive — under a versioned bucket it
        removes the CURRENT version and places a DELETE MARKER; historical
        versions are NOT destroyed. A full physical purge of an orphan would
        require ``list_object_versions`` + ``delete_objects`` with ``VersionId``
        per version — NOT implemented here (FD-11 retention owns that decision).
        """
        if self._bucket is None:
            raise ReconcilerError(
                "hard delete requires a configured bucket (fail-closed)"
            )
        ref = StorageReference.from_s3(
            bucket=self._bucket,
            key=summary.key,
            version_id=summary.version_id,
        )
        await self._storage.delete(ref, org_id)
        self._metrics.increment_deleted()
        logger.info(
            "storage_orphan_delete_decision",
            run_id=run_id,
            org_id=org_id,
            key=summary.key,
            document_id=document_id,
            versioned_delete_marker=summary.version_id is not None,
        )

    def _log_skip(
        self,
        run_id: str,
        org_id: str,
        summary: StorageObjectSummary,
        reason: str,
        **extra: Any,
    ) -> None:
        logger.info(
            "storage_orphan_object_skipped",
            run_id=run_id,
            org_id=org_id,
            key=summary.key,
            reason=reason,
            dry_run=self._dry_run,
            **extra,
        )


# ── CLI entry point ────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    """Argument parser for ``python -m backend.infrastructure.storage.reconciler``.

    P3b: DRY-RUN ONLY — the CLI exposes NO hard-delete switch. ``--no-dry-run``
    exists to prove the deployment posture, but hard delete stays DISABLED in
    P3b (no mutation occurs either way).
    """
    parser = argparse.ArgumentParser(
        prog="python -m backend.infrastructure.storage.reconciler",
        description=(
            "FD-04 orphan reconciler runtime (P3b). DRY-RUN ONLY: zero "
            "mutations; candidates/eligible objects are classified and logged, "
            "never deleted. Hard delete is DISABLED in P3b."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=True,
        help="Dry-run mode — zero mutations (default, P3b deployment posture).",
    )
    parser.add_argument(
        "--no-dry-run",
        dest="dry_run",
        action="store_false",
        help=(
            "Disable dry-run. NOTE: hard delete is still DISABLED in P3b — "
            "no object is ever deleted by this CLI."
        ),
    )
    parser.add_argument(
        "--org",
        action="append",
        default=[],
        metavar="ORG_ID",
        help="Scan only this org (repeatable). Default: all orgs known to document_intake.",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        default=1000,
        metavar="N",
        help="Bounded listing page size (default 1000).",
    )
    parser.add_argument(
        "--dsn",
        default=None,
        metavar="DSN",
        help="Override DATABASE_SYNC_URL (never logged).",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point. Returns process exit code (0 ok / 1 failed run)."""
    args = build_parser().parse_args(argv)

    from backend.config import Settings

    settings = Settings()
    dsn = args.dsn or settings.DATABASE_SYNC_URL

    # The reconciler scans the canonical S3 store ONLY (local fails closed for
    # list/head). The adapter is built directly from the S3 connection
    # settings — NOT via build_storage_adapter (that factory is write-path
    # oriented and returns the local adapter while writes are OFF). This
    # deliberately does NOT touch service.py or the startup probe.
    from backend.infrastructure.storage.s3 import S3StorageAdapter

    storage = S3StorageAdapter(
        {
            "endpoint_url": settings.STORAGE_S3_ENDPOINT,
            "bucket": settings.STORAGE_S3_BUCKET,
            "access_key": settings.STORAGE_S3_ACCESS_KEY,
            "secret_key": settings.STORAGE_S3_SECRET_KEY,
            "region": settings.STORAGE_S3_REGION,
            "connect_timeout": settings.STORAGE_S3_CONNECT_TIMEOUT,
            "read_timeout": settings.STORAGE_S3_READ_TIMEOUT,
            "max_attempts": settings.STORAGE_S3_MAX_ATTEMPTS,
        }
    )
    db = DocumentIntakeChecker(dsn)
    metrics = OrphanMetrics()

    # Retention windows come from the settings table (registry defaults when the
    # database or a row is unavailable), never from the frozen constants below.
    from backend.core.settings import load_effective_settings_sync

    effective = load_effective_settings_sync(dsn)
    reconciler = OrphanReconciler(
        storage,
        db,
        metrics,
        dry_run=args.dry_run,
        page_size=args.page_size,
        grace_period=timedelta(hours=int(effective["retention.orphan_grace_hours"])),
        eligible_period=timedelta(days=int(effective["retention.orphan_storage_days"])),
    )
    result = asyncio.run(reconciler.run(org_ids=args.org or None))
    print(
        f"run_id={result.run_id} status={result.status} dry_run={result.dry_run} "
        f"scan_total={result.scan_total} candidate_total={result.candidate_total} "
        f"eligible_total={result.eligible_total} deleted_total={result.deleted_total} "
        f"errors_total={result.errors_total}"
    )
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
