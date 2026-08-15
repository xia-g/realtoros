"""Storage error hierarchy (S3-01, FD-05 / FD-03 / FD-04).

Base ``StorageError`` plus a flat set of subclasses. Provider-specific
subclasses are intentionally NOT defined — the application treats all backends
uniformly through this single hierarchy (FD-05, FD-09).

Naming follows the existing ``core.exceptions`` convention: each error is a
plain ``Exception`` subclass carrying a human message. No status codes are
attached here because storage errors are caught and translated at the
application layer; they are not HTTP errors themselves.

RETRYABLE CLASSIFICATION (S3-07C P1, decision (б), 2026-08-15)
--------------------------------------------------------------
Every error type carries a ``retryable: bool`` attribute — a low-cardinality
boolean hint for FUTURE app-level retry wrappers (the current retry policy is
botocore standard mode ``max_attempts=3`` + exponential backoff at the SDK
level; P1 does NOT change any retry logic). The classification is a property
of the error TYPE (never of metric labels — org/doc/key/user ids stay banned,
D2) and is documented per class below:

    StorageUnavailable        retryable=True   transient — network / auth /
                                               availability; a retry may
                                               succeed once the backend is
                                               reachable again (botocore
                                               standard retries already
                                               cover the idempotent calls)
    UploadFailed              retryable=by type — a transport-level write
                                               failure carries retryable=True
                                               (transient); a deterministic-
                                               key overwrite refusal carries
                                               retryable=False (content
                                               differs — retrying cannot fix
                                               it)
    ObjectNotFound            retryable=False  the object does not exist —
                                               retrying will not create it
    IntegrityError            retryable=False  checksum mismatch / content
                                               corruption — retrying the same
                                               bytes cannot fix the data
    InvalidStorageReference   retryable=False  caller bug (bad ref/bucket/key)
                                               — retry is pointless

Consumers: P4 RetryExhaustion alerting and any future app-level retry
wrapper. NOT exposed as a metric (P1 decision: no new metric names beyond the
P1 inventory).
"""

from __future__ import annotations

from typing import Optional


class StorageError(Exception):
    """Base storage exception — all storage failures inherit from this.

    ``retryable`` is a class-level hint: whether retrying the failed
    operation is likely to succeed. Default False (do not claim retryability
    without evidence). Subclasses override it; ``UploadFailed`` sets it per
    instance (see below).
    """

    retryable: bool = False


class StorageUnavailable(StorageError):
    """Storage backend unreachable or not ready (probe/network failure, FD-06).

    Transient by nature (network / auth / availability): a retry may succeed
    once the backend is reachable again. Includes 403/AccessDenied (coarse
    classification — see module docstring).
    """

    retryable: bool = True


class UploadFailed(StorageError):
    """Upload operation failed.

    Carries the reference (and its key) so the application can track the object
    as an orphan candidate when the DB commit fails after a successful put
    (FD-03). The adapter must NOT downgrade this to a local write (FD-05).

    ``key`` / ``ref`` may be the object key (s3) or legacy_uri (local) — kept
    generic so both backends can report what failed without provider types.

    ``retryable`` is per-INSTANCE (classification "по типу", decision (б)):
    - True  — transport-level write failure (transient backend error);
    - False — deterministic-key overwrite refusal (content differs — a retry
      cannot succeed). Default False: do not claim retryability without
      evidence.
    """

    retryable: bool = False

    def __init__(
        self,
        message: str = "Upload failed",
        *,
        ref: Optional[object] = None,
        key: Optional[str] = None,
        retryable: bool = False,
    ) -> None:
        self.ref = ref
        self.key = key
        self.retryable = retryable
        super().__init__(message)


class ObjectNotFound(StorageError):
    """Requested object does not exist (``exists``/``get_to_temp`` miss).

    Retrying cannot create a missing object — never retryable.
    """

    retryable: bool = False


class IntegrityError(StorageError):
    """Checksum mismatch or other content-integrity violation (FD-01).

    Retrying the same bytes cannot fix corrupt content — never retryable.
    """

    retryable: bool = False


class InvalidStorageReference(StorageError):
    """Malformed storage reference (bad provider, negative size, missing field).

    ``reason`` is a short machine-friendly discriminator for tests/logging.
    A caller bug — retry is pointless.
    """

    retryable: bool = False

    def __init__(self, message: str = "Invalid storage reference", *, reason: Optional[str] = None) -> None:
        self.reason = reason
        super().__init__(message)
