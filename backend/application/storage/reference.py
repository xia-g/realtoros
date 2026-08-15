"""StorageReference — frozen value object for binary object identity (FD-01).

Canonical binary storage identity is a *split-column* model, NOT an ``s3://``
URI and NOT the legacy ``storage_uri`` local path (FD-01):

- ``provider``      -- ``'local'`` | ``'s3'``
- ``bucket``        -- None for local, bucket name for s3
- ``key``           -- None for local/legacy, object key for s3
- ``version_id``    -- nullable (S3 versioning handle)
- ``checksum_sha256`` -- SHA-256 of the object bytes
- ``size_bytes``    -- object size (>= 0)
- ``mime_type``     -- content type
- ``legacy_uri``    -- SEPARATE, NON-canonical field carrying the old local
                       absolute path for read-only legacy compatibility only.

Invariants enforced here (no credentials, no FS ops, no boto3/minio, no
``s3://`` parsing, ``storage_uri`` NOT used as canonical):

- ``provider`` must be exactly ``'local'`` or ``'s3'``.
- ``size_bytes`` must be >= 0.
- ``s3``  -> ``bucket`` and ``key`` are required (truthy).
- ``local`` -> ``bucket`` and ``key`` are None, ``legacy_uri`` is required.

This is a pure value object: 0 I/O, 0 framework deps, 0 credentials.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

from backend.application.storage.errors import InvalidStorageReference

_VALID_PROVIDERS = ("local", "s3")


@dataclass(frozen=True)
class StorageReference:
    """Where a binary object lives — provider-neutral, frozen, no I/O.

    Construct via ``StorageReference.from_s3(...)`` or
    ``StorageReference.from_local(legacy_uri)``. Direct construction is allowed
    but runs the same validation in ``__post_init__``.
    """

    provider: str  # 'local' | 's3'
    bucket: Optional[str] = None
    key: Optional[str] = None
    version_id: Optional[str] = None
    checksum_sha256: Optional[str] = None
    size_bytes: int = 0
    mime_type: Optional[str] = None
    # Non-canonical legacy local path (read-only compatibility only, FD-01).
    legacy_uri: Optional[str] = None

    def __post_init__(self) -> None:
        if self.provider not in _VALID_PROVIDERS:
            raise InvalidStorageReference(
                f"invalid storage provider: {self.provider!r} "
                f"(expected one of {_VALID_PROVIDERS})",
                reason="unknown_provider",
            )
        if self.size_bytes < 0:
            raise InvalidStorageReference(
                f"size_bytes must be >= 0, got {self.size_bytes}",
                reason="negative_size",
            )

        if self.provider == "s3":
            if not self.bucket:
                raise InvalidStorageReference(
                    "s3 reference requires a non-empty bucket",
                    reason="missing_bucket",
                )
            if not self.key:
                raise InvalidStorageReference(
                    "s3 reference requires a non-empty key",
                    reason="missing_key",
                )
            if self.legacy_uri is not None:
                raise InvalidStorageReference(
                    "s3 reference must not carry a legacy_uri",
                    reason="legacy_uri_on_s3",
                )
        elif self.provider == "local":
            if self.bucket is not None:
                raise InvalidStorageReference(
                    "local reference must not carry a bucket",
                    reason="bucket_on_local",
                )
            if self.key is not None:
                raise InvalidStorageReference(
                    "local reference must not carry a key",
                    reason="key_on_local",
                )
            if not self.legacy_uri:
                raise InvalidStorageReference(
                    "local reference requires a non-empty legacy_uri",
                    reason="missing_legacy_uri",
                )

    # ── Constructors ────────────────────────────────────────────────────

    @classmethod
    def from_s3(
        cls,
        bucket: str,
        key: str,
        *,
        version_id: Optional[str] = None,
        checksum_sha256: Optional[str] = None,
        size_bytes: int = 0,
        mime_type: Optional[str] = None,
    ) -> "StorageReference":
        """Build an S3 reference from a bucket + object key (FD-02)."""
        return cls(
            provider="s3",
            bucket=bucket,
            key=key,
            version_id=version_id,
            checksum_sha256=checksum_sha256,
            size_bytes=size_bytes,
            mime_type=mime_type,
            legacy_uri=None,
        )

    @classmethod
    def from_local(cls, legacy_uri: str) -> "StorageReference":
        """Build a legacy/local reference carrying the old absolute path only.

        The legacy path is stored in ``legacy_uri`` — it is NOT canonical
        identity (FD-01). New objects must never use this.
        """
        return cls(
            provider="local",
            bucket=None,
            key=None,
            legacy_uri=legacy_uri,
        )

    # ── Derived helpers ─────────────────────────────────────────────────

    @property
    def is_s3(self) -> bool:
        return self.provider == "s3"

    @property
    def is_local(self) -> bool:
        return self.provider == "local"


@dataclass(frozen=True)
class StorageObjectSummary:
    """One entry of a bounded object listing (P3a, FD-04 reconciler input).

    Provider-neutral record produced by ``ObjectStoragePort.list_objects``.
    Unlike ``StorageReference`` it describes an *observed* object (its key,
    size, last-modified time and — when the backend exposes it — a version id);
    it is not a write target and carries no credentials.

    ``metadata`` is the backend's user-metadata dict when the listing path can
    provide it cheaply (e.g. S3 ``head_object``), else ``None``. P3a listing
    (``ListObjectsV2``) does NOT return metadata — the S3 adapter leaves it
    ``None``; populating it via per-object HEAD is a later slice (P3b).

    Invariants: ``key`` is required and non-empty; ``size_bytes`` >= 0.
    """

    key: str
    size_bytes: int = 0
    last_modified: Optional[datetime] = None
    version_id: Optional[str] = None
    metadata: Optional[dict[str, Any]] = None

    def __post_init__(self) -> None:
        if not self.key:
            raise InvalidStorageReference(
                "object summary requires a non-empty key",
                reason="missing_key",
            )
        if self.size_bytes < 0:
            raise InvalidStorageReference(
                f"size_bytes must be >= 0, got {self.size_bytes}",
                reason="negative_size",
            )
