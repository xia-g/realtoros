"""P2 (D6) — structured storage_op logging tests.

Hermetic unit tests (mocked boto3, no network) verifying:

1. ``S3StorageAdapter`` emits ``storage_op`` events with
   operation/outcome/duration_ms/org-scoped ``key_prefix`` on BOTH success
   and failure for put/get_to_temp/exists/delete.
2. ``error_type`` is present ONLY on failure; a ``storage_op`` event NEVER
   carries a document_id, the full object key, checksum, credentials,
   endpoint or bucket.
3. ``probe_storage`` emits ``operation=probe`` events (success / failure /
   config-validation failure) and is a strict no-op (no events) when S3
   writes are OFF.
4. The documents.py S3 write-path emits ``outcome=db_write`` and
   ``outcome=pipeline_complete`` events with an org-scoped ``key_prefix``
   and no document_id.
"""

from __future__ import annotations

import hashlib
import io
import uuid as _uuid
from unittest.mock import MagicMock

import botocore
import pytest
from structlog.testing import capture_logs

from backend.api.routes import documents as documents_module
from backend.application.storage.errors import (
    IntegrityError,
    StorageUnavailable,
    UploadFailed,
)
from backend.application.storage.reference import StorageReference
from backend.infrastructure.storage.s3 import S3StorageAdapter
from backend.infrastructure.storage.service import probe_storage

pytestmark = pytest.mark.asyncio

_BUCKET = "realtoros-private"
_ORG = "org-1"
_DOC = "doc-abc123"
_KEY = f"organizations/{_ORG}/documents/{_DOC}/original"
_CONTENT = b"private document bytes for storage logging test"
_CHECKSUM = hashlib.sha256(_CONTENT).hexdigest()

_CFG = {
    "endpoint_url": "http://127.0.0.1:9000",
    "bucket": _BUCKET,
    "access_key": "test-access-key",
    "secret_key": "test-secret-key",
    "region": "us-east-1",
    "connect_timeout": 5,
    "read_timeout": 30,
    "max_attempts": 3,
}

# Secret-like values that must NEVER appear in any storage_op event.
_FORBIDDEN_SUBSTRINGS = (
    "test-access-key",
    "test-secret-key",
    "127.0.0.1:9000",
    _BUCKET,
)


def _s3_ref() -> StorageReference:
    return StorageReference.from_s3(
        bucket=_BUCKET,
        key=_KEY,
        checksum_sha256=_CHECKSUM,
        size_bytes=len(_CONTENT),
    )


def _client_error(code: str = "404", message: str = "Not Found"):
    return botocore.exceptions.ClientError(
        {"Error": {"Code": code, "Message": message}}, "Op"
    )


@pytest.fixture
def mock_client(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr("boto3.client", lambda *a, **k: client)
    return client


@pytest.fixture
def adapter(mock_client) -> S3StorageAdapter:
    return S3StorageAdapter(_CFG)


def _assert_storage_op_fields(
    events,
    *,
    operation: str,
    outcome: str,
    org: str = _ORG,
    error_type: str | None = None,
) -> dict:
    """Assert exactly one storage_op event for operation/outcome + field invariants."""
    matches = [
        e
        for e in events
        if e.get("event") == "storage_op"
        and e.get("operation") == operation
        and e.get("outcome") == outcome
    ]
    assert len(matches) == 1, (
        f"expected exactly one storage_op {operation}/{outcome} event, got {matches}"
    )
    ev = matches[0]
    assert ev["key_prefix"] == f"organizations/{org}/documents/..."
    assert isinstance(ev["duration_ms"], (int, float))
    if error_type is not None:
        assert ev.get("error_type") == error_type
    else:
        assert "error_type" not in ev
    # P2 D6 invariants: never document_id / full key / checksum / secrets.
    assert "document_id" not in ev
    assert _DOC not in str(ev)
    assert _KEY not in str(ev)
    assert _CHECKSUM not in str(ev)
    for secret in _FORBIDDEN_SUBSTRINGS:
        assert secret not in str(ev)
    return ev


# ============================================================================
# 1. S3StorageAdapter storage_op events
# ============================================================================


class TestAdapterPutLogging:
    async def test_put_success(self, adapter, mock_client):
        mock_client.head_object.side_effect = _client_error("404")
        mock_client.upload_fileobj.return_value = {}
        with capture_logs() as logs:
            await adapter.put(_s3_ref(), _CONTENT, _ORG)
        _assert_storage_op_fields(logs, operation="put", outcome="success")

    async def test_put_idempotent_noop_success(self, adapter, mock_client):
        mock_client.head_object.return_value = {
            "VersionId": "v1",
            "ContentLength": len(_CONTENT),
            "ContentType": "application/pdf",
            "Metadata": {"checksum-sha256": _CHECKSUM},
        }
        with capture_logs() as logs:
            await adapter.put(_s3_ref(), _CONTENT, _ORG)
        _assert_storage_op_fields(logs, operation="put", outcome="success")

    async def test_put_overwrite_refusal_failure(self, adapter, mock_client):
        mock_client.head_object.return_value = {
            "VersionId": "v1",
            "ContentLength": len(_CONTENT),
            "Metadata": {"checksum-sha256": "0" * 64},
        }
        with pytest.raises(UploadFailed):
            with capture_logs() as logs:
                await adapter.put(_s3_ref(), _CONTENT, _ORG)
        _assert_storage_op_fields(
            logs, operation="put", outcome="failure", error_type="UploadFailed"
        )

    async def test_put_upload_error_failure(self, adapter, mock_client):
        mock_client.head_object.side_effect = _client_error("404")
        mock_client.upload_fileobj.side_effect = _client_error("InternalError", "boom")
        with pytest.raises(UploadFailed):
            with capture_logs() as logs:
                await adapter.put(_s3_ref(), _CONTENT, _ORG)
        _assert_storage_op_fields(
            logs, operation="put", outcome="failure", error_type="UploadFailed"
        )

    async def test_put_network_failure(self, adapter, mock_client):
        mock_client.head_object.side_effect = _client_error("404")
        mock_client.upload_fileobj.side_effect = (
            botocore.exceptions.EndpointConnectionError(
                endpoint_url="http://127.0.0.1:9000"
            )
        )
        with pytest.raises(StorageUnavailable):
            with capture_logs() as logs:
                await adapter.put(_s3_ref(), _CONTENT, _ORG)
        _assert_storage_op_fields(
            logs, operation="put", outcome="failure", error_type="StorageUnavailable"
        )


class TestAdapterGetLogging:
    async def test_get_success(self, adapter, mock_client):
        mock_client.get_object.return_value = {"Body": io.BytesIO(_CONTENT)}
        with capture_logs() as logs:
            tmp = await adapter.get_to_temp(_s3_ref(), _ORG)
        tmp.unlink()
        _assert_storage_op_fields(logs, operation="get", outcome="success")

    async def test_get_failure(self, adapter, mock_client):
        mock_client.get_object.side_effect = botocore.exceptions.ReadTimeoutError(
            endpoint_url="http://127.0.0.1:9000"
        )
        with pytest.raises(StorageUnavailable):
            with capture_logs() as logs:
                await adapter.get_to_temp(_s3_ref(), _ORG)
        _assert_storage_op_fields(
            logs, operation="get", outcome="failure", error_type="StorageUnavailable"
        )

    async def test_get_checksum_mismatch_failure(self, adapter, mock_client):
        mock_client.get_object.return_value = {"Body": io.BytesIO(b"different bytes!!")}
        with pytest.raises(IntegrityError):
            with capture_logs() as logs:
                await adapter.get_to_temp(_s3_ref(), _ORG)
        _assert_storage_op_fields(
            logs, operation="get", outcome="failure", error_type="IntegrityError"
        )


class TestAdapterExistsLogging:
    async def test_exists_true(self, adapter, mock_client):
        mock_client.head_object.return_value = {"ContentLength": 1}
        with capture_logs() as logs:
            assert await adapter.exists(_s3_ref(), _ORG) is True
        _assert_storage_op_fields(logs, operation="exists", outcome="success")

    async def test_exists_false_404_is_success(self, adapter, mock_client):
        mock_client.head_object.side_effect = _client_error("404")
        with capture_logs() as logs:
            assert await adapter.exists(_s3_ref(), _ORG) is False
        # A genuine 404 miss is a successful outcome, NOT a failure.
        _assert_storage_op_fields(logs, operation="exists", outcome="success")

    async def test_exists_failure(self, adapter, mock_client):
        mock_client.head_object.side_effect = _client_error("403", "AccessDenied")
        with pytest.raises(StorageUnavailable):
            with capture_logs() as logs:
                await adapter.exists(_s3_ref(), _ORG)
        _assert_storage_op_fields(
            logs, operation="exists", outcome="failure", error_type="StorageUnavailable"
        )


class TestAdapterDeleteLogging:
    async def test_delete_success(self, adapter, mock_client):
        mock_client.delete_object.return_value = {}
        with capture_logs() as logs:
            await adapter.delete(_s3_ref(), _ORG)
        _assert_storage_op_fields(logs, operation="delete", outcome="success")

    async def test_delete_failure(self, adapter, mock_client):
        mock_client.delete_object.side_effect = _client_error("InternalError", "boom")
        with pytest.raises(UploadFailed):
            with capture_logs() as logs:
                await adapter.delete(_s3_ref(), _ORG)
        _assert_storage_op_fields(
            logs, operation="delete", outcome="failure", error_type="UploadFailed"
        )


# ============================================================================
# 2. probe_storage storage_op events
# ============================================================================


class _ProbeSettings:
    STORAGE_BACKEND = "s3"
    STORAGE_S3_WRITES_ENABLED = True
    STORAGE_S3_ENDPOINT = "http://127.0.0.1:9000"
    STORAGE_S3_BUCKET = _BUCKET
    STORAGE_S3_ACCESS_KEY = "test-access-key"
    STORAGE_S3_SECRET_KEY = "test-secret-key"
    STORAGE_S3_REGION = "us-east-1"
    STORAGE_S3_CONNECT_TIMEOUT = 5
    STORAGE_S3_READ_TIMEOUT = 30
    STORAGE_S3_MAX_ATTEMPTS = 3

    def validate_storage_config(self):
        return None


class _ProbeSettingsNoWrites(_ProbeSettings):
    STORAGE_S3_WRITES_ENABLED = False


class _ProbeSettingsBadConfig(_ProbeSettings):
    def validate_storage_config(self):
        raise ValueError("contradictory storage config")


_PROBE_ORG = "storage-startup-probe"
_PROBE_PREFIX = f"organizations/{_PROBE_ORG}/documents/..."


class TestProbeStorageLogging:
    async def test_probe_success(self, monkeypatch):
        fixed = _uuid.UUID("12345678-1234-5678-1234-567812345678")
        monkeypatch.setattr("backend.infrastructure.storage.service.uuid.uuid4", lambda: fixed)
        client = MagicMock()
        client.head_object.side_effect = _client_error("404")
        client.upload_fileobj.return_value = {}
        client.delete_object.return_value = {}
        client.get_object.return_value = {"Body": io.BytesIO(b"s3-probe-" + fixed.bytes)}
        monkeypatch.setattr("boto3.client", lambda *a, **k: client)

        with capture_logs() as logs:
            await probe_storage(_ProbeSettings())

        events = [e for e in logs if e.get("event") == "storage_op"]
        probe_events = [e for e in events if e.get("operation") == "probe"]
        assert len(probe_events) == 1
        assert probe_events[0]["outcome"] == "success"
        assert probe_events[0]["key_prefix"] == _PROBE_PREFIX
        assert "error_type" not in probe_events[0]
        # The individual adapter round-trip ops are also logged.
        assert {e["operation"] for e in events} == {"probe", "put", "get", "delete"}

    async def test_probe_storage_failure(self, monkeypatch):
        client = MagicMock()
        client.head_object.side_effect = _client_error("404")
        client.upload_fileobj.side_effect = _client_error("InternalError", "boom")
        monkeypatch.setattr("boto3.client", lambda *a, **k: client)

        with pytest.raises(RuntimeError):
            with capture_logs() as logs:
                await probe_storage(_ProbeSettings())

        probe_events = [
            e
            for e in logs
            if e.get("event") == "storage_op" and e.get("operation") == "probe"
        ]
        assert len(probe_events) == 1
        assert probe_events[0]["outcome"] == "failure"
        assert probe_events[0]["error_type"] == "UploadFailed"
        assert probe_events[0]["key_prefix"] == _PROBE_PREFIX

    async def test_probe_config_validation_failure(self):
        with pytest.raises(RuntimeError):
            with capture_logs() as logs:
                await probe_storage(_ProbeSettingsBadConfig())
        probe_events = [
            e
            for e in logs
            if e.get("event") == "storage_op" and e.get("operation") == "probe"
        ]
        assert len(probe_events) == 1
        assert probe_events[0]["outcome"] == "failure"
        assert probe_events[0]["error_type"] == "ValueError"

    async def test_probe_noop_when_writes_off(self):
        with capture_logs() as logs:
            await probe_storage(_ProbeSettingsNoWrites())
        assert [e for e in logs if e.get("event") == "storage_op"] == []


# ============================================================================
# 3. documents.py S3 write-path storage_op events
# ============================================================================


class _FakeSettings:
    STORAGE_BACKEND = "s3"
    STORAGE_S3_WRITES_ENABLED = True
    STORAGE_S3_BUCKET = _BUCKET


class _FakeAdapter:
    async def put(self, ref, content, org_id):
        return ref


class _FakeRepo:
    def __init__(self):
        self.saved = []

    def save(self, doc):
        self.saved.append(doc)


class _FailingRepo(_FakeRepo):
    def save(self, doc):
        raise RuntimeError("db down")


class _StubFile:
    def __init__(self, content=_CONTENT, content_type="application/pdf", filename="invoice.pdf"):
        self.content = content
        self.content_type = content_type
        self.filename = filename

    async def read(self):
        return self.content


class TestDocumentsS3WritePathLogging:
    async def test_db_write_and_pipeline_complete_events(self, monkeypatch):
        monkeypatch.setattr(documents_module, "settings", _FakeSettings())
        monkeypatch.setattr(
            "backend.infrastructure.storage.service.build_storage_adapter",
            lambda settings: _FakeAdapter(),
        )
        repo = _FakeRepo()
        monkeypatch.setattr(documents_module, "_get_repo", lambda: repo)
        monkeypatch.setattr(
            documents_module, "_serialize_doc", lambda doc: {"document_id": doc.document_id}
        )

        with capture_logs() as logs:
            await documents_module.upload_document(
                request=None, file=_StubFile(), organization_id=_ORG
            )

        db_events = [
            e
            for e in logs
            if e.get("event") == "storage_op" and e.get("outcome") == "db_write"
        ]
        pc_events = [
            e
            for e in logs
            if e.get("event") == "storage_op" and e.get("outcome") == "pipeline_complete"
        ]
        assert len(db_events) == 1
        assert len(pc_events) == 1
        for ev in db_events + pc_events:
            assert ev["key_prefix"] == f"organizations/{_ORG}/documents/..."
            assert isinstance(ev["duration_ms"], (int, float))
            assert "document_id" not in ev
            assert _DOC not in str(ev)
        assert len(repo.saved) == 1
        assert repo.saved[0].storage_provider == "s3"
        assert repo.saved[0].storage_bucket == _BUCKET

    async def test_db_write_failure_event(self, monkeypatch):
        monkeypatch.setattr(documents_module, "settings", _FakeSettings())
        monkeypatch.setattr(
            "backend.infrastructure.storage.service.build_storage_adapter",
            lambda settings: _FakeAdapter(),
        )
        monkeypatch.setattr(documents_module, "_get_repo", lambda: _FailingRepo())
        monkeypatch.setattr(
            documents_module, "_serialize_doc", lambda doc: {"document_id": doc.document_id}
        )

        with pytest.raises(RuntimeError):
            with capture_logs() as logs:
                await documents_module.upload_document(
                    request=None, file=_StubFile(), organization_id=_ORG
                )

        db_events = [
            e
            for e in logs
            if e.get("event") == "storage_op" and e.get("outcome") == "db_write"
        ]
        assert len(db_events) == 1
        assert db_events[0]["outcome"] == "db_write"
        assert db_events[0]["error_type"] == "RuntimeError"
        assert db_events[0]["key_prefix"] == f"organizations/{_ORG}/documents/..."
        assert "document_id" not in db_events[0]
        # pipeline_complete must NOT be logged when the DB write failed.
        pc_events = [
            e
            for e in logs
            if e.get("event") == "storage_op"
            and e.get("outcome") == "pipeline_complete"
        ]
        assert pc_events == []
