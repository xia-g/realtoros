"""Storage observability — ``StorageMetrics`` in-memory aggregator (S3-07C P1).

P1 of the S3-07C remediation plan (closes gate D1/D3/D5): move the S3-06
test reference metric semantics into production and wire a storage source
into the live ``/metrics`` exporter.

Pattern copy of ``AutomationMetrics``
(``backend/services/automation/observability.py:89-166``): a thread-safe
in-memory counters + durations aggregator that a Prometheus exporter can
replace later without touching the call sites. Deliberately LABEL-LESS —
the D2 invariant (org / document / key / user ids banned from metric names
and labels) is enforced by construction: there are no label dimensions at
all, only plain metric names.

Metric inventory (canonical names — single source of truth for the adapter,
the upload path, the startup probe and the tests; names match the S3-06
reference set ``tests/integration/test_s3_06_e2e_failure.py`` so the test
reference semantics become production):

Counters:
- ``storage_put_total``                — successful PUT (adapter ``put``)
- ``storage_get_total``                — successful GET (adapter ``get_to_temp``)
- ``storage_db_write_total``           — upload-path DB commit (``repo.save``)
- ``storage_resolve_total``            — storage-reference resolution (reserved;
                                        no call site in P1)
- ``storage_ocr_read_total``           — OCR read-path (reserved; no call site
                                        in P1)
- ``storage_pipeline_complete_total``  — upload pipeline completed (S3 branch)
- ``storage_read_failure_total``       — any read-path failure (get_to_temp)
- ``storage_unavailable_total``        — ``StorageUnavailable`` (probe/network/
                                        auth/availability)
- ``storage_checksum_mismatch_total``  — ``IntegrityError`` checksum mismatch
- ``storage_integrity_error_total``    — any ``IntegrityError`` (NEW, P1)
- ``storage_upload_failed_total``      — ``UploadFailed`` (NEW, P1)
- ``storage_object_not_found_total``   — ``ObjectNotFound`` (NEW, P1)
- ``storage_probe_success_total``      — startup probe succeeded (writes ON)
- ``storage_probe_failure_total``      — startup probe failed / config invalid

Durations (seconds, summary stats in snapshot):
- ``storage_put_latency_seconds``
- ``storage_get_latency_seconds``
- ``storage_db_write_latency_seconds``
- ``storage_resolve_latency_seconds``
- ``storage_ocr_read_latency_seconds``
- ``storage_read_failure_latency_seconds``

NOT carried over from the S3-06 test set: the test gauges
``storage_pending_operations`` / ``storage_backlog_age_seconds`` (queue/age
semantics belong to the reconciler — orphan family names were settled in P3)
and the orphan counters (canonical P3 names live in ``reconciler.py``).
No ``storage_retryable_*`` metric exists: the retryable classification is a
property of the error hierarchy (``application/storage/errors.py``), not a
metric dimension (P1 decision (б)).

Every canonical counter/duration is PRE-SEEDED (0 / empty) at construction so
the full storage inventory always appears on the live ``/metrics`` exposition
— a zero family is diagnostic (writes OFF ⇒ all zeros, exactly as expected).
"""

from __future__ import annotations

import threading
from typing import Any

from backend.application.storage.errors import (
    IntegrityError,
    ObjectNotFound,
    StorageError,
    StorageUnavailable,
    UploadFailed,
)

__all__ = [
    "ALL_COUNTER_NAMES",
    "ALL_DURATION_NAMES",
    "STORAGE_CHECKSUM_MISMATCH_TOTAL",
    "STORAGE_DB_WRITE_LATENCY_SECONDS",
    "STORAGE_DB_WRITE_TOTAL",
    "STORAGE_GET_LATENCY_SECONDS",
    "STORAGE_GET_TOTAL",
    "STORAGE_INTEGRITY_ERROR_TOTAL",
    "STORAGE_OBJECT_NOT_FOUND_TOTAL",
    "STORAGE_OCR_READ_LATENCY_SECONDS",
    "STORAGE_OCR_READ_TOTAL",
    "STORAGE_PIPELINE_COMPLETE_TOTAL",
    "STORAGE_PROBE_FAILURE_TOTAL",
    "STORAGE_PROBE_SUCCESS_TOTAL",
    "STORAGE_PUT_LATENCY_SECONDS",
    "STORAGE_PUT_TOTAL",
    "STORAGE_READ_FAILURE_LATENCY_SECONDS",
    "STORAGE_READ_FAILURE_TOTAL",
    "STORAGE_RESOLVE_LATENCY_SECONDS",
    "STORAGE_RESOLVE_TOTAL",
    "STORAGE_UNAVAILABLE_TOTAL",
    "STORAGE_UPLOAD_FAILED_TOTAL",
    "StorageMetrics",
    "storage_metrics",
]

# ---------------------------------------------------------------------------
# Canonical metric names (single source of truth — never string-literal drift)
# ---------------------------------------------------------------------------

# counters
STORAGE_PUT_TOTAL = "storage_put_total"
STORAGE_GET_TOTAL = "storage_get_total"
STORAGE_DB_WRITE_TOTAL = "storage_db_write_total"
STORAGE_RESOLVE_TOTAL = "storage_resolve_total"
STORAGE_OCR_READ_TOTAL = "storage_ocr_read_total"
STORAGE_PIPELINE_COMPLETE_TOTAL = "storage_pipeline_complete_total"
STORAGE_READ_FAILURE_TOTAL = "storage_read_failure_total"
STORAGE_UNAVAILABLE_TOTAL = "storage_unavailable_total"
STORAGE_CHECKSUM_MISMATCH_TOTAL = "storage_checksum_mismatch_total"
STORAGE_INTEGRITY_ERROR_TOTAL = "storage_integrity_error_total"
STORAGE_UPLOAD_FAILED_TOTAL = "storage_upload_failed_total"
STORAGE_OBJECT_NOT_FOUND_TOTAL = "storage_object_not_found_total"
STORAGE_PROBE_SUCCESS_TOTAL = "storage_probe_success_total"
STORAGE_PROBE_FAILURE_TOTAL = "storage_probe_failure_total"

# durations (seconds)
STORAGE_PUT_LATENCY_SECONDS = "storage_put_latency_seconds"
STORAGE_GET_LATENCY_SECONDS = "storage_get_latency_seconds"
STORAGE_DB_WRITE_LATENCY_SECONDS = "storage_db_write_latency_seconds"
STORAGE_RESOLVE_LATENCY_SECONDS = "storage_resolve_latency_seconds"
STORAGE_OCR_READ_LATENCY_SECONDS = "storage_ocr_read_latency_seconds"
STORAGE_READ_FAILURE_LATENCY_SECONDS = "storage_read_failure_latency_seconds"

ALL_COUNTER_NAMES: tuple[str, ...] = (
    STORAGE_PUT_TOTAL,
    STORAGE_GET_TOTAL,
    STORAGE_DB_WRITE_TOTAL,
    STORAGE_RESOLVE_TOTAL,
    STORAGE_OCR_READ_TOTAL,
    STORAGE_PIPELINE_COMPLETE_TOTAL,
    STORAGE_READ_FAILURE_TOTAL,
    STORAGE_UNAVAILABLE_TOTAL,
    STORAGE_CHECKSUM_MISMATCH_TOTAL,
    STORAGE_INTEGRITY_ERROR_TOTAL,
    STORAGE_UPLOAD_FAILED_TOTAL,
    STORAGE_OBJECT_NOT_FOUND_TOTAL,
    STORAGE_PROBE_SUCCESS_TOTAL,
    STORAGE_PROBE_FAILURE_TOTAL,
)

ALL_DURATION_NAMES: tuple[str, ...] = (
    STORAGE_PUT_LATENCY_SECONDS,
    STORAGE_GET_LATENCY_SECONDS,
    STORAGE_DB_WRITE_LATENCY_SECONDS,
    STORAGE_RESOLVE_LATENCY_SECONDS,
    STORAGE_OCR_READ_LATENCY_SECONDS,
    STORAGE_READ_FAILURE_LATENCY_SECONDS,
)


class StorageMetrics:
    """Thread-safe in-memory storage counters / durations (no labels).

    Replaceable by a Prometheus exporter later without touching the call
    sites — services only call ``increment`` / ``record_duration`` /
    ``set_gauge`` and the convenience recorders below.

    Label-less by construction (D2): no label dimensions exist; org /
    document / key / user ids are banned from metric names and labels.
    """

    def __init__(self) -> None:
        # RLock: snapshot() calls duration_stats() while holding the lock.
        self._lock = threading.RLock()
        # Pre-seed every canonical family so the full storage inventory is
        # always visible on /metrics (a zero family is diagnostic — writes
        # OFF ⇒ all zeros, exactly as expected).
        self._counters: dict[str, int] = {name: 0 for name in ALL_COUNTER_NAMES}
        self._durations: dict[str, list[float]] = {
            name: [] for name in ALL_DURATION_NAMES
        }
        self._gauges: dict[str, float] = {}

    # ------------------------------------------------------------------ #
    # recording (generic primitives — mirror AutomationMetrics)          #
    # ------------------------------------------------------------------ #

    def increment(self, name: str, value: int = 1) -> None:
        """Increment a counter (no label dimensions — org/doc/key ids banned)."""
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + value

    def record_duration(self, name: str, seconds: float) -> None:
        """Record one duration sample (in-memory summary)."""
        with self._lock:
            self._durations.setdefault(name, []).append(max(0.0, seconds))

    def set_gauge(self, name: str, value: float) -> None:
        """Set a gauge (latest value wins)."""
        with self._lock:
            self._gauges[name] = value

    # ------------------------------------------------------------------ #
    # recording (canonical convenience recorders — enforce the names)    #
    # ------------------------------------------------------------------ #

    def record_put(self, seconds: float) -> None:
        """A PUT succeeded: count it and record its latency."""
        self.increment(STORAGE_PUT_TOTAL)
        self.record_duration(STORAGE_PUT_LATENCY_SECONDS, seconds)

    def record_get(self, seconds: float) -> None:
        """A GET succeeded: count it and record its latency."""
        self.increment(STORAGE_GET_TOTAL)
        self.record_duration(STORAGE_GET_LATENCY_SECONDS, seconds)

    def record_db_write(self, seconds: float) -> None:
        """The upload-path DB commit succeeded."""
        self.increment(STORAGE_DB_WRITE_TOTAL)
        self.record_duration(STORAGE_DB_WRITE_LATENCY_SECONDS, seconds)

    def record_resolve(self, seconds: float) -> None:
        """A storage-reference resolution succeeded."""
        self.increment(STORAGE_RESOLVE_TOTAL)
        self.record_duration(STORAGE_RESOLVE_LATENCY_SECONDS, seconds)

    def record_ocr_read(self, seconds: float) -> None:
        """An OCR read-path fetch succeeded."""
        self.increment(STORAGE_OCR_READ_TOTAL)
        self.record_duration(STORAGE_OCR_READ_LATENCY_SECONDS, seconds)

    def record_pipeline_complete(self) -> None:
        """The upload pipeline completed (S3 branch, after DB commit)."""
        self.increment(STORAGE_PIPELINE_COMPLETE_TOTAL)

    def record_read_failure(self, seconds: float, exc: StorageError) -> None:
        """A read-path (``get_to_temp``) failure: count + latency + type."""
        self.increment(STORAGE_READ_FAILURE_TOTAL)
        self.record_duration(STORAGE_READ_FAILURE_LATENCY_SECONDS, seconds)
        self.record_error(exc)

    def record_error(self, exc: StorageError) -> None:
        """Increment the type-specific error counter for a translated error.

        Mapping (P1 spec table, D3): separate names per error type — NOT a
        single ``storage_errors_total`` (labels are banned, D2).

        - ``StorageUnavailable``  -> ``storage_unavailable_total``
        - ``IntegrityError``      -> ``storage_checksum_mismatch_total``
                                   + ``storage_integrity_error_total``
        - ``UploadFailed``        -> ``storage_upload_failed_total``
        - ``ObjectNotFound``      -> ``storage_object_not_found_total``
        - ``InvalidStorageReference`` / base ``StorageError`` -> NO counter
          (validation errors are caller bugs, not storage failures; no name
          exists in the P1 inventory and none is invented).
        """
        if isinstance(exc, StorageUnavailable):
            self.increment(STORAGE_UNAVAILABLE_TOTAL)
        elif isinstance(exc, IntegrityError):
            self.increment(STORAGE_CHECKSUM_MISMATCH_TOTAL)
            self.increment(STORAGE_INTEGRITY_ERROR_TOTAL)
        elif isinstance(exc, UploadFailed):
            self.increment(STORAGE_UPLOAD_FAILED_TOTAL)
        elif isinstance(exc, ObjectNotFound):
            self.increment(STORAGE_OBJECT_NOT_FOUND_TOTAL)

    def record_probe_success(self) -> None:
        """Startup storage probe succeeded (writes ON)."""
        self.increment(STORAGE_PROBE_SUCCESS_TOTAL)

    def record_probe_failure(self) -> None:
        """Startup storage probe failed (config invalid / probe error)."""
        self.increment(STORAGE_PROBE_FAILURE_TOTAL)

    # ------------------------------------------------------------------ #
    # reads                                                              #
    # ------------------------------------------------------------------ #

    def counter(self, name: str) -> int:
        with self._lock:
            return self._counters.get(name, 0)

    def gauge(self, name: str) -> float:
        with self._lock:
            return self._gauges.get(name, 0.0)

    def duration_stats(self, name: str) -> dict[str, float]:
        """Summary stats for one duration metric (count/avg/min/max)."""
        with self._lock:
            samples = list(self._durations.get(name, ()))
        if not samples:
            return {"count": 0, "avg": 0.0, "min": 0.0, "max": 0.0}
        return {
            "count": len(samples),
            "avg": round(sum(samples) / len(samples), 4),
            "min": round(min(samples), 4),
            "max": round(max(samples), 4),
        }

    def duration_samples(self, name: str) -> list[float]:
        """Raw duration samples (Prometheus summary needs exact sum)."""
        with self._lock:
            return list(self._durations.get(name, ()))

    def snapshot(self) -> dict[str, Any]:
        """Full in-memory snapshot (internal observability, NOT a public API)."""
        with self._lock:
            return {
                "counters": dict(self._counters),
                "gauges": dict(self._gauges),
                "durations": {
                    name: self.duration_stats(name) for name in sorted(self._durations)
                },
            }


#: Process-wide singleton. The adapter, the upload path and the startup probe
#: all share this one aggregator; ``main.py`` appends it to ``metric_sources``
#: so every family reaches the live ``/metrics`` exposition. Tests that need
#: isolation construct their own ``StorageMetrics`` and pass/assign it.
storage_metrics: StorageMetrics = StorageMetrics()
