"""ObjectStoragePort — provider-neutral async storage Protocol (S3-01).

Contract-only. This Protocol defines the application/infra boundary for binary
object storage (FD-05, FD-07, FD-09). It contains:

- NO boto3 / minio / provider-specific types or imports.
- NO credentials or auth configuration.
- NO authorization logic — ``org_id`` is passed through on every method but
  isolation/authorization is resolved upstream (FD-07); the adapter only
  performs a defensive key-prefix check.
- NO retries, NO fallback, NO adapter instantiation.
- NO filesystem behavior.

Every method receives a validated ``StorageReference`` and the trusted
``org_id`` (sourced from the authenticated actor's membership chain, FD-07).

Raised exceptions (declared by the implementer, not enforced here):
``StorageUnavailable``, ``UploadFailed``, ``ObjectNotFound``, ``IntegrityError``,
``InvalidStorageReference`` — all from ``backend.application.storage.errors``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Optional, Protocol, runtime_checkable

from backend.application.storage.reference import (
    StorageObjectSummary,
    StorageReference,
)


@runtime_checkable
class ObjectStoragePort(Protocol):
    """Async, provider-neutral binary object store boundary.

    Implementations (LocalStorageAdapter, S3StorageAdapter) are introduced in
    later S3 phases — this module ships no adapter.
    """

    async def put(
        self,
        ref: StorageReference,
        content: Any,
        org_id: str,
        *,
        metadata: Optional[dict[str, Any]] = None,
    ) -> StorageReference:
        """Store ``content`` at ``ref`` and return the persisted reference.

        Raises ``UploadFailed`` on a write failure (FD-05: never silently
        downgrades to a local write). Carries ``ref``/``s3_key`` for orphan
        tracking when the DB commit fails after a successful put (FD-03).
        """
        ...

    async def get_to_temp(self, ref: StorageReference, org_id: str) -> Path:
        """Materialize the object to a secure scoped temp file; caller cleans up.

        Used by OCR and other processors (FD-08). The adapter owns the temp
        location; the caller is responsible for deleting it after use.
        """
        ...

    async def exists(self, ref: StorageReference, org_id: str) -> bool:
        """Return True if the object referenced by ``ref`` is present."""
        ...

    async def delete(self, ref: StorageReference, org_id: str) -> None:
        """Delete the object referenced by ``ref`` (infra primitive only).

        NOTE: this is a raw storage primitive. The *decision* to invoke it is
        owned by the application lifecycle / retention policy (FD-11): logical
        document deletion sets an eligibility timestamp and a cleanup worker
        hard-deletes only after the retention window elapses. This method does
        not consult retention state.
        """
        ...

    async def head_object(self, key: str, org_id: str) -> StorageObjectSummary:
        """Fetch one observed object's metadata (HEAD) — FD-04 reconciler input (P3b).

        ``key`` is an object key previously observed by ``list_objects``. The
        implementation validates the key against the tenant namespace
        ``organizations/{org_id}/documents/`` (FD-07) and resolves its own
        configured bucket — the caller stays provider/bucket-agnostic.

        Returns a ``StorageObjectSummary`` carrying the backend's user
        metadata (``document-id`` / ``organization-id`` / ``checksum-sha256``
        under S3's ``x-amz-meta-*`` keys), size, last-modified and version id.

        Errors (fail-closed, never downgraded to a miss):
        * genuinely missing object -> ``ObjectNotFound``
        * permission / availability / network -> ``StorageUnavailable``
        * empty ``org_id`` / ``key`` / tenant-prefix mismatch ->
          ``InvalidStorageReference``

        The local provider does not implement HEAD: it raises
        ``StorageUnavailable`` ("head not supported for local provider").
        """
        ...

    async def list_objects(
        self,
        org_id: str,
        *,
        prefix: Optional[str] = None,
        page_size: int = 1000,
    ) -> AsyncIterator[list[StorageObjectSummary]]:
        """Stream a BOUNDED, paginated listing of objects for one tenant.

        Used by the FD-04 orphan reconciler. Hard requirements:

        * NEVER loads the whole bucket (or whole tenant namespace) into memory.
          The returned async iterator yields one *page* at a time — each page
          holds at most ``page_size`` records — and pages are fetched lazily
          (the next page is fetched only when the consumer advances the
          iterator). Memory use is bounded by one page.
        * The scan is confined to the tenant namespace: implementations derive
          the tenant prefix ``organizations/{org_id}/documents/`` from the
          trusted ``org_id`` (FD-02, FD-07 — never taken from user payload).
          ``prefix`` is an OPTIONAL extra sub-prefix appended AFTER the tenant
          prefix (e.g. ``artifacts/``); it can never escape the tenant
          namespace.
        * ``page_size`` bounds each page (S3 ``MaxKeys``); default 1000.
        * Each record is a ``StorageObjectSummary`` (key, size_bytes,
          last_modified, version_id, metadata). P3a listing carries only what
          the backend's list API returns (S3 ``ListObjectsV2`` has no object
          metadata); ``metadata`` is ``None`` until a later slice (P3b).

        An empty namespace yields an empty stream (no pages). Listing failures
        (network / access denied / backend error) raise ``StorageUnavailable``
        from the iterator; an empty/invalid ``org_id`` or ``page_size < 1``
        raises ``InvalidStorageReference``.
        """
        ...
