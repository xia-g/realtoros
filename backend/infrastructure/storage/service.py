"""Storage factory + fail-closed startup probe (S3-04).

This module is the composition root for selecting a concrete
``ObjectStoragePort`` implementation and for verifying S3 readiness at
application startup (FD-06 fail-closed).

It deliberately contains NO domain logic, NO authorization, and NO SQL
(FD-09). It only decides *which* adapter serves the upload write-path and
*touches* S3 only when S3 writes are explicitly enabled.

Flag semantics (FD-10):
    STORAGE_BACKEND               'local' | 's3'     (default 'local')
    STORAGE_S3_WRITES_ENABLED     0 | 1              (default 0 / False)
    STORAGE_LEGACY_READ_FALLBACK_ENABLED 0 | 1        (default 1 / True)

Selection (``build_storage_adapter``):
    - backend == 'local'            -> LocalStorageAdapter (legacy read).
    - backend == 's3' AND writes OFF -> LocalStorageAdapter (legacy read only;
      the upload path still writes local files itself in this mode — see
      documents.py — and this adapter is used only for reads/fallback).
    - backend == 's3' AND writes ON  -> S3StorageAdapter (wired into the
      upload write-path; LocalStorageAdapter read is NOT used for writes).

Fail-closed startup (``probe_storage``):
    - Runs ONLY when STORAGE_S3_WRITES_ENABLED is True.
    - Performs a put + get + delete of a tiny sentinel object in a
      probe-prefix. Verifies endpoint, bucket, credentials, and permissions.
    - On ANY failure -> raises RuntimeError (hard). The app MUST fail to start;
      it MUST NOT fall back to local (FD-05, FD-06).
    - NEVER auto-creates the bucket. NEVER writes to a non-configured bucket.
    - If writes are OFF, the probe is a no-op (read-only / local mode is safe).
    - Contradictory config (writes ON + backend != 's3') -> raises (FD-06).
"""

from __future__ import annotations

import asyncio
import time
import uuid

import structlog

from backend.application.storage.errors import (
    StorageError,
    StorageUnavailable,
)
from backend.application.storage.reference import StorageReference
from backend.config import Settings
from backend.infrastructure.storage.metrics import storage_metrics

# P2 (D6): module-scoped structlog logger for structured storage_op events.
logger = structlog.get_logger(__name__)


def build_storage_adapter(settings: Settings):
    """Return the concrete ``ObjectStoragePort`` for the configured mode.

    Resolution order (FD-05, FD-10):

    * S3 writes enabled (backend=='s3' AND STORAGE_S3_WRITES_ENABLED) ->
      ``S3StorageAdapter`` built from the S3 connection settings.
    * Otherwise -> ``LocalStorageAdapter`` in read-only mode (``allow_writes``
      is False). This includes backend=='local' and the
      backend=='s3'/writes-disabled read-only staging mode.

    The caller is responsible for passing ``org_id`` on every adapter call;
    this factory never authorizes (FD-07).
    """
    s3_enabled = (
        settings.STORAGE_BACKEND == "s3"
        and settings.STORAGE_S3_WRITES_ENABLED
    )

    if s3_enabled:
        from backend.infrastructure.storage.s3 import S3StorageAdapter

        return S3StorageAdapter(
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

    from backend.infrastructure.storage.local import LocalStorageAdapter

    # Read-only legacy adapter. Local writes in the upload path are performed
    # directly by documents.py in local mode (matching the pre-S3-04 behavior);
    # this adapter is for reads/legacy fallback only (FD-05).
    allowed_roots = _legacy_allowed_roots(settings)
    return LocalStorageAdapter(allowed_roots, allow_writes=False)


def _legacy_allowed_roots(settings: Settings) -> list:
    """Compute allowlisted roots for the LocalStorageAdapter.

    Mirrors the legacy UPLOAD_DIR computation in documents.py so the legacy
    read adapter can resolve existing local files.
    """
    from pathlib import Path

    roots = []
    override = getattr(settings, "DOCUMENT_STORAGE_ROOT", "") or ""
    if override.strip():
        roots.append(Path(override.strip()))
    data_dir = getattr(settings, "DATA_DIR", None)
    if data_dir:
        roots.append(Path(data_dir) / "uploads")
    roots.append(Path("/tmp/realtoros-uploads"))
    return roots


def build_local_write_adapter(settings: Settings):
    """Return a *write-enabled* LocalStorageAdapter for local-only mode.

    Used by the canonical document upload path (P0.6-M5) when the S3 write
    path is disabled. Kept in this composition root so storage selection
    remains in one place (FD-09); the adapter itself enforces path safety and
    atomic writes. Never used when S3 writes are enabled (FD-05).
    """
    from backend.infrastructure.storage.local import LocalStorageAdapter

    return LocalStorageAdapter(_legacy_allowed_roots(settings), allow_writes=True)


def local_upload_root(settings: Settings):
    """Return the primary local root for canonical document binaries."""
    return _legacy_allowed_roots(settings)[0]


async def probe_storage(settings: Settings) -> None:
    """Fail-closed startup probe (FD-06).

    If ``STORAGE_S3_WRITES_ENABLED`` is False, this is a no-op (local /
    read-only mode is safe). If True, it verifies the S3 backend is reachable
    and writable with the configured credentials by performing a put + get +
    delete of a tiny sentinel object under a dedicated probe prefix.

    On ANY failure (network, auth, permissions, missing bucket) it raises
    ``RuntimeError`` with a clear message. The application startup MUST treat
    this as fatal — there is NO fallback to local (FD-05/06).

    Raises:
        RuntimeError: if writes are enabled but the probe fails, OR if the
            configuration is contradictory (writes ON + backend != 's3').

    Probe metrics (P1, S3-07C D5): ``storage_probe_success_total`` /
    ``storage_probe_failure_total`` are incremented on EVERY outcome branch
    EXCEPT the writes-OFF no-op (no metric is incremented when the probe does
    not run — see the early return below).
    """
    # Contradictory config is always fatal, regardless of probe outcome.
    try:
        settings.validate_storage_config()
    except ValueError as exc:
        storage_metrics.record_probe_failure()
        logger.error(
            "storage_op",
            operation="probe",
            outcome="failure",
            error_type="ValueError",
            key_prefix="",
        )
        raise RuntimeError(f"Storage config validation failed: {exc}") from exc

    if not settings.STORAGE_S3_WRITES_ENABLED:
        # Safe modes: local backend, or read-only staging (s3 backend, writes
        # off). No probe required — strict no-op, NO probe metric incremented
        # and NO storage_op event emitted (the probe did not run).
        return

    # Writes enabled -> the backend is guaranteed 's3' by validate_storage_config.
    from backend.infrastructure.storage.s3 import S3StorageAdapter

    adapter = S3StorageAdapter(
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

    # Deterministic, isolated probe key. Uses a synthetic org id so the adapter's
    # tenant-prefix invariant (FD-07) is satisfied without a real org.
    probe_org = "storage-startup-probe"
    probe_key = f"organizations/{probe_org}/documents/probe-{uuid.uuid4().hex}/original"
    payload = b"s3-probe-" + uuid.uuid4().bytes
    ref = StorageReference.from_s3(
        bucket=settings.STORAGE_S3_BUCKET,
        key=probe_key,
        checksum_sha256=_sha256(payload),
        size_bytes=len(payload),
        mime_type="application/octet-stream",
    )

    # P2 (D6): the overall probe round-trip is timed from here; the individual
    # adapter calls (put/get_to_temp/delete) emit their own storage_op events.
    start = time.perf_counter()

    try:
        put_ref = await adapter.put(ref, payload, probe_org)
        got = await adapter.get_to_temp(put_ref, probe_org)
        try:
            if got.read_bytes() != payload:
                raise StorageUnavailable("S3 probe round-trip content mismatch")
        finally:
            try:
                got.unlink()
            except OSError:
                pass
        # Best-effort cleanup of the probe object (not strictly required, but
        # tidy). A failure here is surfaced as a probe failure.
        await adapter.delete(put_ref, probe_org)
    except StorageError as exc:
        storage_metrics.record_probe_failure()
        logger.error(
            "storage_op",
            operation="probe",
            outcome="failure",
            duration_ms=round((time.perf_counter() - start) * 1000, 2),
            key_prefix=f"organizations/{probe_org}/documents/...",
            error_type=type(exc).__name__,
        )
        raise RuntimeError(
            f"S3 storage startup probe FAILED (writes enabled): {exc}. "
            f"Application startup aborted — no fallback to local storage (FD-06)."
        ) from exc
    except Exception as exc:  # noqa: BLE001 — fail-closed must catch anything
        storage_metrics.record_probe_failure()
        logger.error(
            "storage_op",
            operation="probe",
            outcome="failure",
            duration_ms=round((time.perf_counter() - start) * 1000, 2),
            key_prefix=f"organizations/{probe_org}/documents/...",
            error_type=type(exc).__name__,
        )
        raise RuntimeError(
            f"S3 storage startup probe FAILED unexpectedly (writes enabled): "
            f"{type(exc).__name__}: {exc}. Application startup aborted — no "
            f"fallback to local storage (FD-06)."
        ) from exc

    # Probe completed without raising -> success.
    storage_metrics.record_probe_success()
    logger.info(
        "storage_op",
        operation="probe",
        outcome="success",
        duration_ms=round((time.perf_counter() - start) * 1000, 2),
        key_prefix=f"organizations/{probe_org}/documents/...",
    )


def _sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def build_storage_adapter_sync(settings: Settings):
    """Synchronous wrapper around ``build_storage_adapter`` for non-async call sites.

    Provided for parity; the upload path is async and should use
    ``build_storage_adapter`` directly within the event loop.
    """
    return build_storage_adapter(settings)
