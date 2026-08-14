"""Storage error hierarchy (S3-01, FD-05 / FD-03 / FD-04).

Base ``StorageError`` plus a flat set of subclasses. Provider-specific
subclasses are intentionally NOT defined — the application treats all backends
uniformly through this single hierarchy (FD-05, FD-09).

Naming follows the existing ``core.exceptions`` convention: each error is a
plain ``Exception`` subclass carrying a human message. No status codes are
attached here because storage errors are caught and translated at the
application layer; they are not HTTP errors themselves.
"""

from __future__ import annotations

from typing import Optional


class StorageError(Exception):
    """Base storage exception — all storage failures inherit from this."""


class StorageUnavailable(StorageError):
    """Storage backend unreachable or not ready (probe/network failure, FD-06)."""


class UploadFailed(StorageError):
    """Upload operation failed.

    Carries the reference (and its key) so the application can track the object
    as an orphan candidate when the DB commit fails after a successful put
    (FD-03). The adapter must NOT downgrade this to a local write (FD-05).

    ``key`` / ``ref`` may be the object key (s3) or legacy_uri (local) — kept
    generic so both backends can report what failed without provider types.
    """

    def __init__(
        self,
        message: str = "Upload failed",
        *,
        ref: Optional[object] = None,
        key: Optional[str] = None,
    ) -> None:
        self.ref = ref
        self.key = key
        super().__init__(message)


class ObjectNotFound(StorageError):
    """Requested object does not exist (``exists``/``get_to_temp`` miss)."""


class IntegrityError(StorageError):
    """Checksum mismatch or other content-integrity violation (FD-01)."""


class InvalidStorageReference(StorageError):
    """Malformed storage reference (bad provider, negative size, missing field).

    ``reason`` is a short machine-friendly discriminator for tests/logging.
    """

    def __init__(self, message: str = "Invalid storage reference", *, reason: Optional[str] = None) -> None:
        self.reason = reason
        super().__init__(message)
