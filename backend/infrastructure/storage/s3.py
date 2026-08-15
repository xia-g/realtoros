"""S3StorageAdapter — private-only generic S3 adapter behind ObjectStoragePort (S3-03).

ROLE
----
An *infrastructure* adapter that stores binary objects in a single private S3
bucket (MinIO-compatible; no MinIO-specific SDK — standard ``boto3`` only). It
is created but NOT wired into any running route/handler (hard boundary: see the
package ``__init__``). ZERO production runtime behavior change. It implements
the application ``ObjectStoragePort`` (see ``backend.application.storage.port``)
and never imports domain/auth/task code.

The async Port methods are thin wrappers that delegate the blocking ``boto3``
client calls to a worker thread via ``asyncio.to_thread`` — keeping the storage
boundary async without pulling in an async-S3-only dependency.

CONFIGURATION (constructor-injected, NEVER hardcoded, NEVER logged)
------------------------------------------------------------------
The adapter is configured by passing either a ``config`` object/dict or explicit
keyword arguments:

    endpoint_url     -- S3 endpoint (e.g. http://127.0.0.1:9000 for MinIO).
    bucket           -- single private target bucket (e.g. ``realtoros-private``).
    access_key       -- IAM-style access key id.
    secret_key       -- secret access key (NEVER logged, NEVER in __repr__).
    region           -- AWS region (default ``'us-east-1'``).
    connect_timeout  -- socket connect timeout seconds (default 5).
    read_timeout     -- socket read timeout seconds (default 30).
    max_attempts     -- boto3 retry ``max_attempts`` (default 3).

No configuration is read from ``settings.py`` or any environment here; the caller
(a future DI composition root) supplies it. For tests the adapter is built
directly with a test config.

PRIVATE-ONLY (security invariant)
---------------------------------
* Uploads set NO public ACL and NO public-read grant; the object is private.
* No presigned URLs are generated, and none are ever logged.
* No cross-bucket access: every operation is confined to the configured bucket.
* No credential, endpoint, or secret is ever written to logs or exception text.
* Object keys are confined to the trusted ``organizations/{org_id}/documents/``
  namespace (see tenant-prefix enforcement below).

BUCKET ENFORCEMENT (fail-closed)
--------------------------------
``ref.bucket`` MUST equal the configured bucket. Any other bucket (including
``None``) is rejected with ``InvalidStorageReference`` — the adapter never
creates a bucket and never writes outside its configured bucket.

TENANT-PREFIX ENFORCEMENT (defensive invariant check, NOT authorization)
------------------------------------------------------------------------
If ``org_id`` is provided and ``ref.key`` is present, the key MUST start with
``organizations/{org_id}/documents/``. A mismatch is rejected with
``InvalidStorageReference``. This is a *defensive* namespace check only — the
adapter performs NO membership/authorization resolution (FD-07). ``org_id`` is
trusted upstream context.

IDEMPOTENCY (deterministic key + checksum)
------------------------------------------
* Object absent  -> upload the object.
* Object exists + identical SHA-256 -> idempotent success (no re-upload;
  returns the existing ``StorageReference`` with its version id / size).
* Object exists + DIFFERENT checksum    -> refuse overwrite, raise
  ``UploadFailed`` (deterministic-key overwrite protection). No silent
  destructive overwrite is ever performed.

CHECKSUM (SHA-256)
------------------
Computed locally before PUT and verified after GET when ``ref.checksum_sha256``
is present. ETag is deliberately NOT used as a checksum source (it is not the
SHA-256 of the object for multipart uploads). A mismatch raises
``IntegrityError``.

MULTIPART / STREAMING (large files)
-----------------------------------
Uploads use ``upload_fileobj`` with a ``TransferConfig``
(``multipart_threshold=8 MiB``, ``multipart_chunksize=8 MiB``) so objects larger
than the threshold are streamed to S3 in multipart parts without loading the
whole object into memory once ``boto3``'s transfer manager takes over. Downloads
stream the object body in chunks into a secure temp file while computing the
SHA-256, again avoiding full in-memory buffering.

RETRY POLICY
------------
boto3 configured with ``retries={'mode': 'standard', 'max_attempts': N}``
(``N`` = ``max_attempts``, default 3) — bounded exponential backoff via
botocore. Retries are limited to retryable (idempotent) S3 calls; HEAD/GET/PUT
of a deterministic key are safe to retry. No hidden infinite retry.

TIMEOUTS
--------
``connect_timeout`` (default 5s) and ``read_timeout`` (default 30s) are applied
through the boto3 client ``Config``. Bounded — no infinite waits.

ERROR TRANSLATION (no botocore type escapes the port)
----------------------------------------------------
``botocore.exceptions.*`` are never allowed to cross the port boundary:

* ``ConnectTimeoutError`` / ``EndpointConnectionError`` / ``ReadTimeoutError``
  -> ``StorageUnavailable``
* ``ClientError`` with HTTP 403 / ``AccessDenied`` -> ``StorageUnavailable``
* ``ClientError`` with 404 / ``NoSuchKey`` / ``NoSuchBucket`` -> ``ObjectNotFound``
  (on read/stat/delete) or ``False`` from ``exists()`` for a missing object
* ``ClientError`` for an upload failure -> ``UploadFailed``
* checksum mismatch -> ``IntegrityError``
* bad ref / bucket / key / prefix -> ``InvalidStorageReference``

Exception *messages* never include the secret key, access key, or endpoint.

DELETE SEMANTICS
----------------
``delete`` removes the EXACT object key only — never recursive over a prefix,
never the bucket, never version-aware bulk wipe. Under bucket versioning, a
delete creates a *delete marker* (the latest version) and does NOT necessarily
destroy all prior non-current versions; physical hard-deletion of all versions
is a separate retention/lifecycle concern (FD-11). This method is a raw storage
primitive; the *decision* to call it is owned by retention policy.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
import time
from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path
from typing import Any, Optional, Union

import boto3
import structlog
from botocore.client import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)

# TransferConfig lives in the deferred boto3.s3.transfer submodule; import it
# explicitly (boto3.s3 is not a static attribute until accessed).
from boto3.s3.transfer import TransferConfig  # noqa: E402

from backend.application.storage.errors import (
    IntegrityError,
    InvalidStorageReference,
    ObjectNotFound,
    StorageError,
    StorageUnavailable,
    UploadFailed,
)
from backend.application.storage.reference import (
    StorageObjectSummary,
    StorageReference,
)
from backend.infrastructure.storage.metrics import StorageMetrics, storage_metrics

__all__ = ["S3StorageAdapter"]

# P2 (D6): module-scoped structlog logger for structured storage_op events.
logger = structlog.get_logger(__name__)

# Default values (documented in the module docstring).
_DEFAULT_REGION = "us-east-1"
_DEFAULT_CONNECT_TIMEOUT = 5
_DEFAULT_READ_TIMEOUT = 30
_DEFAULT_MAX_ATTEMPTS = 3

# Multipart transfer configuration.
_MULTIPART_THRESHOLD = 8 * 1024 * 1024  # 8 MiB
_MULTIPART_CHUNKSIZE = 8 * 1024 * 1024  # 8 MiB

# Provider-safe metadata key names (boto3 lowercases; they become
# x-amz-meta-document-id / x-amz-meta-organization-id / x-amz-meta-checksum-sha256).
_META_DOCUMENT_ID = "document-id"
_META_ORGANIZATION_ID = "organization-id"
_META_CHECKSUM_SHA256 = "checksum-sha256"

# Streaming download chunk size.
_DOWNLOAD_CHUNK_SIZE = 8 * 1024 * 1024  # 8 MiB

_TENANT_PREFIX_TEMPLATE = "organizations/{org_id}/documents/"

# Bounded listing: default page size for ListObjectsV2 MaxKeys (S3 service
# default is 1000; pages are fetched lazily — never the whole bucket).
_DEFAULT_LIST_PAGE_SIZE = 1000


def _sha256_of_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_of_stream(stream: Any) -> str:
    """Compute SHA-256 of a readable, seekable stream without assuming size."""
    h = hashlib.sha256()
    pos = stream.tell()
    stream.seek(0)
    try:
        for chunk in iter(lambda: stream.read(_DOWNLOAD_CHUNK_SIZE), b""):
            h.update(chunk)
    finally:
        stream.seek(pos)
    return h.hexdigest()


def _coerce_config_value(config: Union[dict, object, None], key: str, default: Any) -> Any:
    """Pull ``key`` from a dict or attribute-bearing object, else ``default``."""
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def _emit_storage_op(
    *,
    operation: str,
    outcome: str,
    duration_ms: float,
    org_id: Optional[str],
    error_type: Optional[str] = None,
) -> None:
    """Emit a structured ``storage_op`` event (P2 D6).

    Tenant-scoped ONLY: ``key_prefix`` is derived from ``org_id`` and NEVER
    contains a document id, the full object key, checksum, credentials,
    endpoint, bucket or DSN. ``error_type`` is present only on failures.
    """
    event: dict[str, Any] = {
        "operation": operation,
        "outcome": outcome,
        "duration_ms": round(duration_ms, 2),
        "key_prefix": f"organizations/{org_id}/documents/..." if org_id else "",
    }
    if error_type is not None:
        event["error_type"] = error_type
    (logger.error if outcome == "failure" else logger.info)("storage_op", **event)


class S3StorageAdapter:
    """Private-only generic S3 adapter conforming to ``ObjectStoragePort``.

    All network I/O runs through ``boto3`` inside worker threads; the public
    methods are async and delegate via ``asyncio.to_thread``.

    Credentials and endpoint are constructor-injected and never logged or
    exposed via ``repr``.
    """

    def __init__(
        self,
        config: Union[dict, object, None] = None,
        *,
        endpoint_url: Optional[str] = None,
        bucket: Optional[str] = None,
        access_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        region: Optional[str] = None,
        connect_timeout: Optional[int] = None,
        read_timeout: Optional[int] = None,
        max_attempts: Optional[int] = None,
        metrics: Optional[StorageMetrics] = None,
    ) -> None:
        self._endpoint_url = endpoint_url or _coerce_config_value(config, "endpoint_url", None)
        self._bucket = bucket or _coerce_config_value(config, "bucket", None)
        self._access_key = access_key or _coerce_config_value(config, "access_key", None)
        self._secret_key = secret_key or _coerce_config_value(config, "secret_key", None)
        self._region = region or _coerce_config_value(config, "region", _DEFAULT_REGION)
        self._connect_timeout = connect_timeout or _coerce_config_value(
            config, "connect_timeout", _DEFAULT_CONNECT_TIMEOUT
        )
        self._read_timeout = read_timeout or _coerce_config_value(
            config, "read_timeout", _DEFAULT_READ_TIMEOUT
        )
        self._max_attempts = max_attempts or _coerce_config_value(
            config, "max_attempts", _DEFAULT_MAX_ATTEMPTS
        )
        # StorageMetrics aggregator (P1, S3-07C): the process-wide singleton
        # by default; tests inject a fresh instance to assert on counters.
        self._metrics = metrics if metrics is not None else storage_metrics

        if not self._bucket:
            raise InvalidStorageReference(
                "S3StorageAdapter requires a configured bucket",
                reason="missing_bucket_config",
            )

        client_config = Config(
            retries={"mode": "standard", "max_attempts": int(self._max_attempts)},
            connect_timeout=int(self._connect_timeout),
            read_timeout=int(self._read_timeout),
            # Private-only: never auto-apply any public ACL default.
            s3={"addressing_style": "auto"},
        )

        self._client = boto3.client(
            "s3",
            endpoint_url=self._endpoint_url,
            aws_access_key_id=self._access_key,
            aws_secret_access_key=self._secret_key,
            region_name=self._region,
            config=client_config,
        )

    # ── representation (no secrets) ────────────────────────────────────────

    def __repr__(self) -> str:
        return (
            f"S3StorageAdapter(bucket={self._bucket!r}, "
            f"region={self._region!r}, endpoint_url={self._endpoint_url!r})"
        )

    # ── internal validation ───────────────────────────────────────────────

    def _validate_reference(self, ref: StorageReference, org_id: Optional[str]) -> None:
        """Fail-closed reference / bucket / tenant-prefix checks."""
        if ref.provider != "s3":
            raise InvalidStorageReference(
                f"S3StorageAdapter can only serve s3 references, got {ref.provider!r}",
                reason="provider_not_s3",
            )
        if not ref.key:
            raise InvalidStorageReference(
                "s3 reference requires a non-empty key",
                reason="missing_key",
            )
        # Bucket enforcement: must match the configured private bucket.
        if ref.bucket != self._bucket:
            raise InvalidStorageReference(
                f"ref bucket {ref.bucket!r} does not match configured "
                f"bucket {self._bucket!r}",
                reason="bucket_mismatch",
            )
        # Tenant-prefix invariant (defensive; not authorization — FD-07).
        if org_id and not ref.key.startswith(_TENANT_PREFIX_TEMPLATE.format(org_id=org_id)):
            raise InvalidStorageReference(
                f"key {ref.key!r} does not match trusted tenant prefix "
                f"'organizations/{org_id}/documents/'",
                reason="tenant_prefix_mismatch",
            )

    # ── SDK error translation ─────────────────────────────────────────────

    @staticmethod
    def _translate_error(exc: Exception, *, operation: str, key: Optional[str] = None) -> Exception:
        """Map a raw botocore exception to the storage error hierarchy."""
        if isinstance(exc, (ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError)):
            return StorageUnavailable(
                f"S3 {operation} unreachable (network/timeout) for key={key!r}"
            )
        if isinstance(exc, ClientError):
            code = exc.response.get("Error", {}).get("Code", "")
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code in ("AccessDenied", "403") or status == 403:
                return StorageUnavailable(
                    f"S3 {operation} denied (access/permission) for key={key!r}"
                )
            if code in ("NoSuchKey", "NoSuchBucket", "404", "NoSuchVersion") or status == 404:
                # A missing scan target (bucket/prefix) is an environment /
                # availability problem for list, not a per-object miss.
                if operation == "list":
                    return StorageUnavailable(
                        f"S3 list failed: bucket or prefix unavailable (code={code})"
                    )
                return ObjectNotFound(f"S3 object not found for key={key!r}")
            # Other client errors: classify by operation.
            if operation in ("put", "delete"):
                return UploadFailed(
                    f"S3 {operation} failed for key={key!r} (code={code})",
                    key=key,
                    # Transient backend write failure — an app-level retry may
                    # succeed (P1 retryable classification, decision (б)).
                    retryable=True,
                )
            if operation == "list":
                return StorageUnavailable(
                    f"S3 list failed for prefix={key!r} (code={code})"
                )
            return ObjectNotFound(f"S3 object not found for key={key!r} (code={code})")
        if isinstance(exc, BotoCoreError):
            return StorageUnavailable(f"S3 {operation} failed for key={key!r}: {type(exc).__name__}")
        # Unexpected non-boto3 error: do not leak it raw.
        return StorageUnavailable(f"S3 {operation} unexpected failure for key={key!r}")

    def _head_object_sync(self, key: str) -> dict:
        """Return HEAD metadata dict, or raise ObjectNotFound / StorageUnavailable."""
        try:
            return self._client.head_object(Bucket=self._bucket, Key=key)
        except (ClientError, BotoCoreError, ConnectTimeoutError, EndpointConnectionError,
                ReadTimeoutError) as exc:
            translated = self._translate_error(exc, operation="head", key=key)
            # exists() relies on ObjectNotFound meaning "absent", but a 403 must
            # NOT be downgraded to a miss — only a genuine 404 is "absent".
            # Raise the *translated* error, never the raw botocore exception.
            if isinstance(translated, ObjectNotFound):
                raise translated
            raise translated

    # ── ObjectStoragePort implementation ──────────────────────────────────

    async def put(
        self,
        ref: StorageReference,
        content: Any,
        org_id: str,
        *,
        metadata: Optional[dict[str, Any]] = None,
    ) -> StorageReference:
        """Store ``content`` at ``ref`` (private, checksum-validated, idempotent).

        Deterministic-key idempotency: same key + same content -> success
        without re-upload; same key + different content -> ``UploadFailed``.
        """
        self._validate_reference(ref, org_id)

        # P1 metrics: operation timing starts after validation.
        start = time.perf_counter()

        # Compute SHA-256 locally (streaming for file-like, in-memory for bytes).
        if isinstance(content, (bytes, bytearray, memoryview)):
            data = bytes(content)
            checksum = _sha256_of_bytes(data)
            body = BytesIO(data)
            size_bytes = len(data)
        elif hasattr(content, "read"):
            body = content
            checksum = _sha256_of_stream(content)
            body.seek(0)
            size_bytes = None  # unknown until upload completes / HEAD
        else:
            data = bytes(content)
            checksum = _sha256_of_bytes(data)
            body = BytesIO(data)
            size_bytes = len(data)

        # Idempotency probe.
        try:
            head = self._head_object_sync(ref.key)
        except ObjectNotFound:
            head = None
        except StorageError as exc:
            # A failed head probe (403 / network / backend) is a put-path
            # failure — count it, never swallow it.
            self._metrics.record_error(exc)
            _emit_storage_op(
                operation="put",
                outcome="failure",
                duration_ms=time.perf_counter() - start,
                org_id=org_id,
                error_type=type(exc).__name__,
            )
            raise
        if head is not None:
            stored = (head.get("Metadata", {}) or {}).get(_META_CHECKSUM_SHA256)
            if stored == checksum:
                # Same content already stored — idempotent no-op success.
                self._metrics.record_put(time.perf_counter() - start)
                _emit_storage_op(
                    operation="put",
                    outcome="success",
                    duration_ms=time.perf_counter() - start,
                    org_id=org_id,
                )
                return StorageReference(
                    provider="s3",
                    bucket=self._bucket,
                    key=ref.key,
                    version_id=head.get("VersionId"),
                    checksum_sha256=checksum,
                    size_bytes=int(head.get("ContentLength", 0)),
                    mime_type=head.get("ContentType"),
                )
            err = UploadFailed(
                f"refusing to overwrite {ref.key!r} with differing content "
                "(deterministic-key overwrite protection)",
                ref=ref,
                key=ref.key,
                retryable=False,  # content differs — a retry cannot succeed
            )
            self._metrics.record_error(err)
            _emit_storage_op(
                operation="put",
                outcome="failure",
                duration_ms=time.perf_counter() - start,
                org_id=org_id,
                error_type="UploadFailed",
            )
            raise err

        # Build provider-safe metadata (no credentials, no PII beyond org/doc id).
        s3_metadata: dict[str, str] = {}
        if metadata:
            s3_metadata.update({str(k): str(v) for k, v in metadata.items()})
        if org_id:
            s3_metadata[_META_ORGANIZATION_ID] = org_id
        doc_id = ref.version_id  # placeholder; real doc id not carried by ref
        s3_metadata[_META_CHECKSUM_SHA256] = checksum
        if ref.key.startswith(_TENANT_PREFIX_TEMPLATE.format(org_id=org_id or "")):
            # Derive a best-effort document id from the key for reconciliation.
            parts = ref.key.split("/")
            # organizations/{org_id}/documents/{document_id}/...
            if len(parts) >= 4 and parts[2] == "documents":
                s3_metadata[_META_DOCUMENT_ID] = parts[3]

        extra_args: dict[str, Any] = {
            "Metadata": s3_metadata,
            # Private-only: explicit private ACL, never public-read.
            "ACL": "private",
        }
        if ref.mime_type:
            extra_args["ContentType"] = ref.mime_type

        transfer_config = TransferConfig(
            multipart_threshold=_MULTIPART_THRESHOLD,
            multipart_chunksize=_MULTIPART_CHUNKSIZE,
        )

        def _upload() -> dict:
            return self._client.upload_fileobj(
                body,
                self._bucket,
                ref.key,
                ExtraArgs=extra_args,
                Config=transfer_config,
            )

        try:
            await asyncio.to_thread(_upload)
        except (ClientError, BotoCoreError, ConnectTimeoutError, EndpointConnectionError,
                ReadTimeoutError) as exc:
            translated = self._translate_error(exc, operation="put", key=ref.key)
            self._metrics.record_error(translated)
            _emit_storage_op(
                operation="put",
                outcome="failure",
                duration_ms=time.perf_counter() - start,
                org_id=org_id,
                error_type=type(translated).__name__,
            )
            raise translated
        finally:
            # Close our own BytesIO; do not close caller-owned streams.
            if isinstance(body, BytesIO):
                body.close()

        # Return the persisted reference (no version id from upload_fileobj;
        # a subsequent HEAD would yield it, but checksum/size are known).
        self._metrics.record_put(time.perf_counter() - start)
        _emit_storage_op(
            operation="put",
            outcome="success",
            duration_ms=time.perf_counter() - start,
            org_id=org_id,
        )
        return StorageReference(
            provider="s3",
            bucket=self._bucket,
            key=ref.key,
            checksum_sha256=checksum,
            size_bytes=size_bytes or 0,
            mime_type=ref.mime_type,
        )

    async def get_to_temp(self, ref: StorageReference, org_id: str) -> Path:
        """Stream the object into a secure temp file; caller owns cleanup.

        The temp file is created via ``tempfile.mkstemp`` with perms ``0o600``
        and a random name carrying NO original filename. If ``ref.checksum_sha256``
        is present, the streamed bytes are verified against it; a mismatch raises
        ``IntegrityError``. A partial temp file is removed on any failure.
        """
        self._validate_reference(ref, org_id)

        # P1 metrics: operation timing starts after validation.
        start = time.perf_counter()

        fd, tmp_path = tempfile.mkstemp(prefix="realtoros-s3-", dir=None)
        os.chmod(tmp_path, 0o600)
        try:
            def _download_and_hash() -> str:
                h = hashlib.sha256()
                with os.fdopen(fd, "wb") as fh:
                    resp = self._client.get_object(Bucket=self._bucket, Key=ref.key)
                    body = resp["Body"]
                    for chunk in iter(lambda: body.read(_DOWNLOAD_CHUNK_SIZE), b""):
                        fh.write(chunk)
                        h.update(chunk)
                    body.close()
                return h.hexdigest()

            actual = await asyncio.to_thread(_download_and_hash)
        except (ClientError, BotoCoreError, ConnectTimeoutError, EndpointConnectionError,
                ReadTimeoutError) as exc:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            translated = self._translate_error(exc, operation="get", key=ref.key)
            # Read-path failure: count + latency + type-specific counter.
            self._metrics.record_read_failure(time.perf_counter() - start, translated)
            _emit_storage_op(
                operation="get",
                outcome="failure",
                duration_ms=time.perf_counter() - start,
                org_id=org_id,
                error_type=type(translated).__name__,
            )
            raise translated
        except BaseException:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

        if ref.checksum_sha256 is not None and actual != ref.checksum_sha256:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            err = IntegrityError(
                f"checksum mismatch for s3 key {ref.key!r}: "
                f"expected {ref.checksum_sha256}, got {actual}"
            )
            # Read-path failure: count + latency + checksum/integrity counters.
            self._metrics.record_read_failure(time.perf_counter() - start, err)
            _emit_storage_op(
                operation="get",
                outcome="failure",
                duration_ms=time.perf_counter() - start,
                org_id=org_id,
                error_type="IntegrityError",
            )
            raise err

        self._metrics.record_get(time.perf_counter() - start)
        _emit_storage_op(
            operation="get",
            outcome="success",
            duration_ms=time.perf_counter() - start,
            org_id=org_id,
        )
        return Path(tmp_path)

    async def exists(self, ref: StorageReference, org_id: str) -> bool:
        """Return True if the object is present.

        HEAD 200 -> True. HEAD 404 -> False. HEAD 403 / network failure ->
        ``StorageUnavailable`` — a permission/availability error is NEVER
        silently reported as ``False``.
        """
        self._validate_reference(ref, org_id)
        start = time.perf_counter()
        try:
            try:
                self._head_object_sync(ref.key)
            except ObjectNotFound:
                # A genuine 404 is a normal miss (False), NOT an error — no
                # metric is incremented (P1).
                _emit_storage_op(
                    operation="exists",
                    outcome="success",
                    duration_ms=time.perf_counter() - start,
                    org_id=org_id,
                )
                return False
        except (ClientError, BotoCoreError, ConnectTimeoutError, EndpointConnectionError,
                ReadTimeoutError) as exc:
            translated = self._translate_error(exc, operation="head", key=ref.key)
            self._metrics.record_error(translated)
            _emit_storage_op(
                operation="exists",
                outcome="failure",
                duration_ms=time.perf_counter() - start,
                org_id=org_id,
                error_type=type(translated).__name__,
            )
            raise translated
        except StorageError as exc:
            # Translated failure escaping the head probe (403 / network):
            # never reported as a miss — count and re-raise (fail-closed).
            self._metrics.record_error(exc)
            _emit_storage_op(
                operation="exists",
                outcome="failure",
                duration_ms=time.perf_counter() - start,
                org_id=org_id,
                error_type=type(exc).__name__,
            )
            raise
        _emit_storage_op(
            operation="exists",
            outcome="success",
            duration_ms=time.perf_counter() - start,
            org_id=org_id,
        )
        return True

    async def delete(self, ref: StorageReference, org_id: str) -> None:
        """Delete the EXACT object key only (no prefix recursion, no bucket).

        Under versioning this places a delete marker; it does not necessarily
        destroy all non-current versions (FD-11 retention is a separate concern).
        """
        self._validate_reference(ref, org_id)
        start = time.perf_counter()

        def _delete() -> None:
            self._client.delete_object(Bucket=self._bucket, Key=ref.key)

        try:
            await asyncio.to_thread(_delete)
        except (ClientError, BotoCoreError, ConnectTimeoutError, EndpointConnectionError,
                ReadTimeoutError) as exc:
            translated = self._translate_error(exc, operation="delete", key=ref.key)
            # A missing object delete is still an error (fail-closed), not a
            # silent success.
            self._metrics.record_error(translated)
            _emit_storage_op(
                operation="delete",
                outcome="failure",
                duration_ms=time.perf_counter() - start,
                org_id=org_id,
                error_type=type(translated).__name__,
            )
            raise translated
        _emit_storage_op(
            operation="delete",
            outcome="success",
            duration_ms=time.perf_counter() - start,
            org_id=org_id,
        )

    # ── bounded / paginated / streamed listing (P3a, FD-04 reconciler) ────

    async def head_object(self, key: str, org_id: str) -> StorageObjectSummary:
        """HEAD one observed key's metadata (P3b, FD-04 reconciler input).

        Implements ``ObjectStoragePort.head_object`` via S3 ``head_object``.
        The key is validated against the trusted tenant namespace
        ``organizations/{org_id}/documents/`` (FD-02/FD-07) before any call;
        the bucket is always the adapter's configured private bucket, so the
        caller never needs to know it.

        Returns a ``StorageObjectSummary`` with ``metadata`` populated from the
        S3 user metadata (``x-amz-meta-document-id`` /
        ``x-amz-meta-organization-id`` / ``x-amz-meta-checksum-sha256`` — the
        provider-safe keys written on upload), plus size, last-modified and
        version id.

        Errors: a genuine 404 raises ``ObjectNotFound``; 403 / network /
        backend errors raise ``StorageUnavailable`` — a permission or
        availability problem is NEVER reported as a miss (fail-closed, the
        reconciler must not classify from an unknown storage state).
        """
        if not org_id:
            raise InvalidStorageReference(
                "head_object requires a non-empty org_id",
                reason="missing_org_id",
            )
        if not key:
            raise InvalidStorageReference(
                "head_object requires a non-empty key",
                reason="missing_key",
            )
        if not key.startswith(_TENANT_PREFIX_TEMPLATE.format(org_id=org_id)):
            raise InvalidStorageReference(
                f"key {key!r} does not match trusted tenant prefix "
                f"'organizations/{org_id}/documents/'",
                reason="tenant_prefix_mismatch",
            )

        head = await asyncio.to_thread(self._head_object_sync, key)
        metadata = head.get("Metadata") or {}
        return StorageObjectSummary(
            key=key,
            size_bytes=int(head.get("ContentLength", 0)),
            last_modified=head.get("LastModified"),
            version_id=head.get("VersionId"),
            metadata=dict(metadata) if metadata else None,
        )

    async def list_objects(
        self,
        org_id: str,
        *,
        prefix: Optional[str] = None,
        page_size: int = _DEFAULT_LIST_PAGE_SIZE,
    ) -> AsyncIterator[list[StorageObjectSummary]]:
        """Stream a bounded, page-by-page listing of one tenant's objects.

        Implements ``ObjectStoragePort.list_objects`` via S3 ``ListObjectsV2``
        with ``MaxKeys=page_size`` and ``ContinuationToken`` pagination. The
        scan is hard-confined to the tenant namespace
        ``organizations/{org_id}/documents/`` (FD-02/FD-07): the prefix is
        DERIVED from the trusted ``org_id`` — it can never come from user
        payload, and an optional extra ``prefix`` is appended AFTER the tenant
        prefix so it cannot escape the namespace.

        Memory bound: one page at a time (at most ``page_size`` summaries).
        Pages are fetched lazily inside the async generator — the next
        ``ListObjectsV2`` call happens only when the consumer advances the
        iterator, and the continuation token from the previous response is
        threaded into the next call. The whole bucket is never materialized.

        ``ListObjectsV2`` does not return user metadata — ``metadata`` is
        ``None`` on every summary (per-object HEAD metadata is a later slice,
        P3b). ``version_id`` is included only when the response carries it.

        An empty tenant namespace yields no pages. Any listing failure
        (network / access denied / backend error) raises
        ``StorageUnavailable`` from the iterator; no botocore exception
        escapes the port.
        """
        if not org_id:
            raise InvalidStorageReference(
                "list_objects requires a non-empty org_id",
                reason="missing_org_id",
            )
        if page_size < 1:
            raise InvalidStorageReference(
                f"page_size must be >= 1, got {page_size}",
                reason="invalid_page_size",
            )

        # FD-02 tenant namespace — prefix derived from trusted org_id only.
        tenant_prefix = _TENANT_PREFIX_TEMPLATE.format(org_id=org_id)
        full_prefix = f"{tenant_prefix}{prefix or ''}"

        continuation_token: Optional[str] = None
        while True:
            def _fetch_page(token: Optional[str]) -> dict:
                kwargs: dict[str, Any] = {
                    "Bucket": self._bucket,
                    "Prefix": full_prefix,
                    "MaxKeys": int(page_size),
                }
                if token:
                    kwargs["ContinuationToken"] = token
                return self._client.list_objects_v2(**kwargs)

            try:
                resp = await asyncio.to_thread(_fetch_page, continuation_token)
            except (ClientError, BotoCoreError, ConnectTimeoutError,
                    EndpointConnectionError, ReadTimeoutError) as exc:
                raise self._translate_error(exc, operation="list", key=full_prefix)

            contents = resp.get("Contents") or []
            page = [
                StorageObjectSummary(
                    key=item["Key"],
                    size_bytes=int(item.get("Size", 0)),
                    last_modified=item.get("LastModified"),
                    version_id=item.get("VersionId"),
                )
                for item in contents
            ]
            if page:
                yield page

            if not resp.get("IsTruncated"):
                break
            continuation_token = resp.get("NextContinuationToken")
            if not continuation_token:
                # Truncated but no token: stop rather than loop forever.
                break
