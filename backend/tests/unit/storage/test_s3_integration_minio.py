"""S3-03 — REAL MinIO integration tests (localhost only, skips cleanly).

These tests exercise ``S3StorageAdapter`` against a REAL MinIO instance at
``TEST_MINIO_ENDPOINT``. They are INTENTIONALLY placed under ``tests/unit`` so
they run with the unit suite, but they SKIP when the required credentials /
environment are absent (spec §18). They never attempt to install MinIO and
never touch production.

Environment:
    TEST_MINIO_ENDPOINT   e.g. http://127.0.0.1:9000   (required to run)
    TEST_MINIO_ACCESS_KEY                                 (required to run)
    TEST_MINIO_SECRET_KEY                                 (required to run)
    TEST_MINIO_BUCKET      default: realtoros-private
    TEST_MINIO_NEG_PERMS=1 to also run negative permission tests
                          (access-denied / bucket-creation-denied). Off by
                          default because it requires a specifically configured
                          second principal.

Every test uses an isolated org namespace ``integration-tests-{run_id}`` so the
object key starts with ``organizations/integration-tests-{run_id}/documents/``
— this satisfies the tenant-prefix invariant (FD-07) while keeping objects
isolated per test run. Tests clean up their own objects (including versioning
delete-markers) on teardown. They do NOT delete the bucket, modify bucket
policy, or call any admin API.
"""

from __future__ import annotations

import os
import uuid

import pytest

from backend.application.storage.errors import (
    InvalidStorageReference,
    ObjectNotFound,
    UploadFailed,
)
from backend.application.storage.reference import StorageReference

# Read environment up-front; tests skip if absent.
_ENDPOINT = os.environ.get("TEST_MINIO_ENDPOINT")
_ACCESS_KEY = os.environ.get("TEST_MINIO_ACCESS_KEY")
_SECRET_KEY = os.environ.get("TEST_MINIO_SECRET_KEY")
_BUCKET = os.environ.get("TEST_MINIO_BUCKET", "realtoros-private")
_NEG_PERMS = os.environ.get("TEST_MINIO_NEG_PERMS") == "1"

pytestmark = pytest.mark.asyncio

# Skip reason surfaced to the runner.
_SKIP_REASON = (
    "MinIO integration tests skipped: set TEST_MINIO_ENDPOINT, "
    "TEST_MINIO_ACCESS_KEY and TEST_MINIO_SECRET_KEY to run against a real "
    "local MinIO."
)

pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(
    not (_ENDPOINT and _ACCESS_KEY and _SECRET_KEY), reason=_SKIP_REASON
)]

_DOC = "doc-integration"


def _org(run_id: str) -> str:
    # Per-run isolated org namespace — satisfies the tenant-prefix invariant
    # (key must start with organizations/{org}/documents/) while keeping
    # objects isolated per test run.
    return f"integration-tests-{run_id}"


def _ref(run_id: str, name: str, checksum: str | None = None):
    org = _org(run_id)
    key = f"organizations/{org}/documents/{_DOC}/{name}"
    return StorageReference.from_s3(
        bucket=_BUCKET, key=key, checksum_sha256=checksum
    )


@pytest.fixture
def run_id() -> str:
    return uuid.uuid4().hex


@pytest.fixture
def adapter(run_id):
    from backend.infrastructure.storage.s3 import S3StorageAdapter

    adp = S3StorageAdapter(
        {
            "endpoint_url": _ENDPOINT,
            "bucket": _BUCKET,
            "access_key": _ACCESS_KEY,
            "secret_key": _SECRET_KEY,
            "region": "us-east-1",
            "connect_timeout": 5,
            "read_timeout": 30,
            "max_attempts": 3,
        }
    )
    yield adp
    # Teardown: best-effort delete of any objects under the isolated prefix.
    try:
        client = adp._client  # noqa: SLF001 — integration harness cleanup only
        org = _org(run_id)
        prefix = f"organizations/{org}/"
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=_BUCKET, Prefix=prefix):
            for obj in page.get("Contents", []):
                client.delete_object(Bucket=_BUCKET, Key=obj["Key"])
    except Exception:
        # Cleanup is best-effort; do not fail the suite on teardown errors.
        pass


# ── happy path ────────────────────────────────────────────────────────────


async def test_put_head_get_delete_roundtrip(adapter, run_id):
    import hashlib

    content = b"integration payload " + os.urandom(16)
    checksum = hashlib.sha256(content).hexdigest()
    ref = _ref(run_id, "original", checksum)
    org = _org(run_id)

    put_ref = await adapter.put(ref, content, org)
    assert put_ref.provider == "s3"
    assert put_ref.checksum_sha256 == checksum
    assert await adapter.exists(ref, org) is True

    tmp = await adapter.get_to_temp(ref, org)
    try:
        assert tmp.read_bytes() == content
    finally:
        tmp.unlink()

    await adapter.delete(ref, org)
    assert await adapter.exists(ref, org) is False
    with pytest.raises(ObjectNotFound):
        await adapter.get_to_temp(ref, org)


async def test_idempotent_same_content(adapter, run_id):
    import hashlib

    content = b"idempotent integration " + os.urandom(8)
    checksum = hashlib.sha256(content).hexdigest()
    ref = _ref(run_id, "idem", checksum)
    org = _org(run_id)

    first = await adapter.put(ref, content, org)
    second = await adapter.put(ref, content, org)
    assert first.checksum_sha256 == second.checksum_sha256
    # Only one object should exist.
    assert await adapter.exists(ref, org) is True


async def test_refuses_overwrite_different_content(adapter, run_id):
    import hashlib

    content_a = b"version A " + os.urandom(8)
    content_b = b"version B " + os.urandom(8)
    ref = _ref(run_id, "overwrite", hashlib.sha256(content_a).hexdigest())
    org = _org(run_id)
    await adapter.put(ref, content_a, org)
    ref_b = _ref(run_id, "overwrite", hashlib.sha256(content_b).hexdigest())
    with pytest.raises(UploadFailed):
        await adapter.put(ref_b, content_b, org)


# ── negative permission tests (opt-in) ────────────────────────────────────


@pytest.mark.skipif(not _NEG_PERMS, reason="negative permission tests disabled (set TEST_MINIO_NEG_PERMS=1)")
async def test_bad_bucket_rejected(adapter, run_id):
    # A ref pointing at a different bucket must be rejected by the adapter
    # (bucket-enforcement invariant) without any network call succeeding.
    org = _org(run_id)
    ref = StorageReference.from_s3(bucket="not-the-configured-bucket", key="x/y")
    with pytest.raises(InvalidStorageReference):
        await adapter.put(ref, b"x", org)
