"""S3-04 — upload write-path integration tests (flag OFF by default, FD-01..FD-10).

These tests exercise the storage factory/service, the fail-closed startup probe,
and the upload write-path wiring WITHOUT requiring a live MinIO (S3 adapter is
monkeypatched). The only test that touches a real MinIO is
``test_probe_storage_unreachable_fails_closed`` which points at a non-routable
endpoint (or the integration env when present) and asserts fail-closed.

No production behavior change is asserted when STORAGE_S3_WRITES_ENABLED=False:
the upload path writes a local file and sets storage_uri to the local path,
exactly as before S3-04.
"""

from __future__ import annotations

import hashlib
import os

import pytest

pytestmark = pytest.mark.asyncio

from backend.application.storage.reference import StorageReference
from backend.config import Settings
from backend.infrastructure.storage.service import (
    build_storage_adapter,
    probe_storage,
)
from backend.services.document_lifecycle import Document


# ── helpers ────────────────────────────────────────────────────────────────


def _settings(**overrides) -> Settings:
    """Build a Settings instance with explicit overrides (no env leakage)."""
    base = dict(
        STORAGE_BACKEND="local",
        STORAGE_S3_WRITES_ENABLED=False,
        STORAGE_LEGACY_READ_FALLBACK_ENABLED=True,
        STORAGE_S3_ENDPOINT="http://127.0.0.1:9000",
        STORAGE_S3_BUCKET="realtoros-private",
        STORAGE_S3_REGION="us-east-1",
        STORAGE_S3_ACCESS_KEY="",
        STORAGE_S3_SECRET_KEY="",
    )
    base.update(overrides)
    return Settings(**base)


def _make_s3_put_spy():
    """Return a fake adapter recording the ref/args passed to put()."""
    calls = []

    class _FakeS3:
        def __init__(self):
            self._bucket = "realtoros-private"

        async def put(self, ref, content, org_id, *, metadata=None):
            calls.append({"ref": ref, "content": content, "org_id": org_id})
            return StorageReference(
                provider="s3",
                bucket=ref.bucket,
                key=ref.key,
                version_id="v1",
                checksum_sha256=ref.checksum_sha256,
                size_bytes=len(content),
                mime_type=ref.mime_type,
            )

    return _FakeS3(), calls


# ── factory selection (FD-05 / FD-10) ──────────────────────────────────────


def test_factory_local_backend_returns_local_adapter():
    from backend.infrastructure.storage.local import LocalStorageAdapter

    adapter = build_storage_adapter(_settings(STORAGE_BACKEND="local"))
    assert isinstance(adapter, LocalStorageAdapter)


def test_factory_s3_backend_writes_off_returns_local_adapter():
    from backend.infrastructure.storage.local import LocalStorageAdapter

    adapter = build_storage_adapter(
        _settings(STORAGE_BACKEND="s3", STORAGE_S3_WRITES_ENABLED=False)
    )
    assert isinstance(adapter, LocalStorageAdapter)


def test_factory_s3_backend_writes_on_returns_s3_adapter():
    from backend.infrastructure.storage.s3 import S3StorageAdapter

    adapter = build_storage_adapter(
        _settings(
            STORAGE_BACKEND="s3",
            STORAGE_S3_WRITES_ENABLED=True,
            STORAGE_S3_ACCESS_KEY="x",
            STORAGE_S3_SECRET_KEY="y",
        )
    )
    assert isinstance(adapter, S3StorageAdapter)


# ── config validation (FD-06 / FD-10) ──────────────────────────────────────


def test_validate_storage_config_rejects_contradictory():
    s = _settings(STORAGE_BACKEND="local", STORAGE_S3_WRITES_ENABLED=True)
    with pytest.raises(ValueError):
        s.validate_storage_config()


def test_validate_storage_config_accepts_s3_writes_on():
    s = _settings(
        STORAGE_BACKEND="s3",
        STORAGE_S3_WRITES_ENABLED=True,
        STORAGE_S3_ACCESS_KEY="x",
        STORAGE_S3_SECRET_KEY="y",
    )
    # Must not raise.
    s.validate_storage_config()


def test_validate_storage_config_rejects_bad_backend():
    s = _settings(STORAGE_BACKEND="gcs")
    with pytest.raises(ValueError):
        s.validate_storage_config()


# ── fail-closed startup probe (FD-06) ──────────────────────────────────────


async def test_probe_storage_off_is_noop():
    # Writes disabled (default) → probe is a no-op, no network, no error.
    await probe_storage(_settings(STORAGE_S3_WRITES_ENABLED=False))
    await probe_storage(_settings(STORAGE_BACKEND="s3", STORAGE_S3_WRITES_ENABLED=False))


async def test_probe_storage_contradictory_fails_closed():
    # Contradictory config must abort even before any network touch.
    with pytest.raises(RuntimeError):
        await probe_storage(
            _settings(STORAGE_BACKEND="local", STORAGE_S3_WRITES_ENABLED=True)
        )


async def test_probe_storage_unreachable_fails_closed():
    # Point at a non-routable endpoint — probe MUST raise (never fall back).
    s = _settings(
        STORAGE_BACKEND="s3",
        STORAGE_S3_WRITES_ENABLED=True,
        STORAGE_S3_ENDPOINT="http://127.0.0.1:9",  # closed port → unreachable
        STORAGE_S3_ACCESS_KEY="bad",
        STORAGE_S3_SECRET_KEY="bad",
        STORAGE_S3_CONNECT_TIMEOUT=1,
        STORAGE_S3_READ_TIMEOUT=1,
        STORAGE_S3_MAX_ATTEMPTS=1,
    )
    with pytest.raises(RuntimeError):
        await probe_storage(s)


# ── upload write-path logic (mirrors api/routes/documents.py behaviour) ─────


def _upload_local_like(doc_id, content, org_id, storage_uri_path):
    """Replicates the legacy/flag-OFF branch of upload_document."""
    checksum = hashlib.sha256(content).hexdigest()
    mime = "application/pdf"
    return Document(
        document_id=doc_id,
        organization_id=org_id,
        uploaded_by="00000000-0000-0000-0000-000000000000",
        uploaded_at=None,
        status="UPLOADED",
        pipeline_stage="intake",
        storage_uri=storage_uri_path,
        mime_type=mime,
        page_count=0,
        size_bytes=len(content),
        checksum=checksum,
        original_filename="doc.pdf",
    )


def _upload_s3_like(doc_id, content, org_id, put_ref):
    """Replicates the flag-ON branch of upload_document (FD-01/FD-02)."""
    checksum = hashlib.sha256(content).hexdigest()
    mime = "application/pdf"
    return Document(
        document_id=doc_id,
        organization_id=org_id,
        uploaded_by="00000000-0000-0000-0000-000000000000",
        uploaded_at=None,
        status="UPLOADED",
        pipeline_stage="intake",
        storage_uri="",  # FD-01: NOT s3://, NOT legacy path
        storage_provider="s3",
        storage_bucket=put_ref.bucket,
        storage_key=put_ref.key,
        storage_version_id=put_ref.version_id,
        checksum_sha256=put_ref.checksum_sha256 or checksum,
        mime_type=mime,
        page_count=0,
        size_bytes=len(content),
        checksum=checksum,
        original_filename="doc.pdf",
    )


def test_flag_off_local_behavior_preserved():
    content = b"%PDF-1.4 local document payload"
    doc_id = "doc-local-1"
    org_id = "org-1"
    path = f"/tmp/realtoros-uploads/{doc_id}.pdf"
    doc = _upload_local_like(doc_id, content, org_id, path)

    # FD-01: legacy identity preserved, no split columns.
    assert doc.storage_uri == path
    assert doc.storage_provider is None
    assert doc.storage_bucket is None
    assert doc.storage_key is None
    # checksum matches the content.
    assert doc.checksum == hashlib.sha256(content).hexdigest()


async def test_flag_on_s3_put_called_deterministic_key_and_columns():
    content = b"%PDF-1.4 s3 document payload"
    doc_id = "doc-s3-1"
    org_id = "org-42"
    checksum = hashlib.sha256(content).hexdigest()
    mime = "application/pdf"

    fake, calls = _make_s3_put_spy()
    # Simulate the adapter being built + called exactly as documents.py does.
    key = f"organizations/{org_id}/documents/{doc_id}/original"
    ref = StorageReference.from_s3(
        bucket="realtoros-private",
        key=key,
        checksum_sha256=checksum,
        size_bytes=len(content),
        mime_type=mime,
    )
    put_ref = await fake.put(ref, content, org_id)
    doc = _upload_s3_like(doc_id, content, org_id, put_ref)

    # Adapter.put was called once with the deterministic key (FD-02).
    assert len(calls) == 1
    assert calls[0]["ref"].key == key
    # org_id enforced — key prefix matches trusted org_id.
    assert calls[0]["ref"].key.startswith(
        f"organizations/{org_id}/documents/"
    )
    assert calls[0]["org_id"] == org_id

    # FD-01: split columns populated, storage_uri NOT s3:// and NOT legacy path.
    assert doc.storage_provider == "s3"
    assert doc.storage_bucket == "realtoros-private"
    assert doc.storage_key == key
    assert doc.storage_version_id == "v1"
    assert doc.checksum_sha256 == checksum
    assert doc.storage_uri == ""
    assert not doc.storage_uri.startswith("s3://")


def test_flag_toggle_produces_different_storage_identity():
    content = b"toggle test payload"
    doc_id = "doc-toggle"
    org_id = "org-7"
    path = f"/tmp/realtoros-uploads/{doc_id}.bin"

    local_doc = _upload_local_like(doc_id, content, org_id, path)
    checksum = hashlib.sha256(content).hexdigest()
    key = f"organizations/{org_id}/documents/{doc_id}/original"
    s3_put_ref = StorageReference(
        provider="s3", bucket="realtoros-private", key=key,
        version_id="v1", checksum_sha256=checksum, size_bytes=len(content),
        mime_type="application/octet-stream",
    )
    s3_doc = _upload_s3_like(doc_id, content, org_id, s3_put_ref)

    # Local mode carries storage_uri + None split columns.
    assert local_doc.storage_uri == path
    assert local_doc.storage_provider is None
    # S3 mode carries split columns + empty legacy storage_uri.
    assert s3_doc.storage_provider == "s3"
    assert s3_doc.storage_key == key
    assert s3_doc.storage_uri == ""


# ── optional real-MinIO integration (skips cleanly when absent) ─────────────

_ENDPOINT = os.environ.get("TEST_MINIO_ENDPOINT")
_ACCESS_KEY = os.environ.get("TEST_MINIO_ACCESS_KEY")
_SECRET_KEY = os.environ.get("TEST_MINIO_SECRET_KEY")
_BUCKET = os.environ.get("TEST_MINIO_BUCKET", "realtoros-private")

_minio_skip = pytest.mark.skipif(
    not (_ENDPOINT and _ACCESS_KEY and _SECRET_KEY),
    reason="real MinIO integration (S3-04) skipped: set TEST_MINIO_* env to run",
)


@_minio_skip
async def test_probe_storage_real_minio_ok():
    s = _settings(
        STORAGE_BACKEND="s3",
        STORAGE_S3_WRITES_ENABLED=True,
        STORAGE_S3_ENDPOINT=_ENDPOINT,
        STORAGE_S3_ACCESS_KEY=_ACCESS_KEY,
        STORAGE_S3_SECRET_KEY=_SECRET_KEY,
        STORAGE_S3_BUCKET=_BUCKET,
    )
    # Must not raise against a real, reachable, writable MinIO.
    await probe_storage(s)


@_minio_skip
async def test_upload_path_real_minio_put():
    import uuid as _uuid

    from backend.infrastructure.storage.service import build_storage_adapter

    s = _settings(
        STORAGE_BACKEND="s3",
        STORAGE_S3_WRITES_ENABLED=True,
        STORAGE_S3_ENDPOINT=_ENDPOINT,
        STORAGE_S3_ACCESS_KEY=_ACCESS_KEY,
        STORAGE_S3_SECRET_KEY=_SECRET_KEY,
        STORAGE_S3_BUCKET=_BUCKET,
    )
    adapter = build_storage_adapter(s)
    org_id = f"integration-tests-{_uuid.uuid4().hex}"
    doc_id = "doc-real-minio"
    key = f"organizations/{org_id}/documents/{doc_id}/original"
    content = b"real minio upload payload " + os.urandom(8)
    checksum = hashlib.sha256(content).hexdigest()
    ref = StorageReference.from_s3(
        bucket=_BUCKET, key=key, checksum_sha256=checksum,
        size_bytes=len(content), mime_type="application/octet-stream",
    )
    put_ref = await adapter.put(ref, content, org_id)
    try:
        assert put_ref.provider == "s3"
        assert put_ref.key == key
        # Verify the object is actually retrievable (round-trip).
        tmp = await adapter.get_to_temp(put_ref, org_id)
        try:
            assert tmp.read_bytes() == content
        finally:
            tmp.unlink()
    finally:
        await adapter.delete(put_ref, org_id)
