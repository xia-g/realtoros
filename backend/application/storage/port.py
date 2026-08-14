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

from pathlib import Path
from typing import Any, Optional, Protocol, runtime_checkable

from backend.application.storage.reference import StorageReference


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
