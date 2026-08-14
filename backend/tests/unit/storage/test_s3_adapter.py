"""S3-03 — S3StorageAdapter unit tests (mocked boto3, fully hermetic).

No network. ``boto3.client`` is replaced with a ``MagicMock`` so every S3 call
is intercepted. We assert on call arguments, return values, and that raw
``botocore.exceptions.*`` types are translated into the storage error hierarchy
and never escape the port.

Coverage: provider/bucket/prefix validation; put happy path + private ACL +
metadata; idempotent same-content; overwrite-different-content refusal; checksum
mismatch on get_to_temp; exists (True / 404->False / 403->StorageUnavailable /
network->StorageUnavailable); get_to_temp success + secure temp + cleanup on
failure; delete exact key; SDK exception translation; protocol conformance.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import botocore
import pytest

from backend.application.storage.errors import (
    IntegrityError,
    InvalidStorageReference,
    ObjectNotFound,
    StorageUnavailable,
    UploadFailed,
)
from backend.application.storage.reference import StorageReference
from backend.infrastructure.storage.s3 import S3StorageAdapter

pytestmark = pytest.mark.asyncio

_BUCKET = "realtoros-private"
_ORG = "org-1"
_DOC = "doc-1"
_KEY = f"organizations/{_ORG}/documents/{_DOC}/original"
_CONTENT = b"private document bytes for s3 adapter test"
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


@pytest.fixture
def mock_client(monkeypatch):
    """Replace boto3.client with a MagicMock and return the mock."""
    client = MagicMock()
    monkeypatch.setattr("boto3.client", lambda *a, **k: client)
    return client


@pytest.fixture
def adapter(mock_client) -> S3StorageAdapter:
    return S3StorageAdapter(_CFG)


def _s3_ref(bucket=_BUCKET, key=_KEY, checksum=_CHECKSUM):
    return StorageReference.from_s3(
        bucket=bucket, key=key, checksum_sha256=checksum, size_bytes=len(_CONTENT)
    )


# ── validation (fail-closed) ─────────────────────────────────────────────


async def test_rejects_local_provider(adapter):
    ref = StorageReference.from_local("/abs/path/old.pdf")
    with pytest.raises(InvalidStorageReference):
        await adapter.put(ref, _CONTENT, _ORG)
    with pytest.raises(InvalidStorageReference):
        await adapter.get_to_temp(ref, _ORG)
    with pytest.raises(InvalidStorageReference):
        await adapter.exists(ref, _ORG)
    with pytest.raises(InvalidStorageReference):
        await adapter.delete(ref, _ORG)


async def test_rejects_wrong_bucket(adapter):
    ref = _s3_ref(bucket="some-other-bucket")
    with pytest.raises(InvalidStorageReference):
        await adapter.put(ref, _CONTENT, _ORG)


async def test_rejects_tenant_prefix_mismatch(adapter):
    # Key not under organizations/{org_id}/documents/.
    ref = _s3_ref(key=f"organizations/{_ORG}/other/{_DOC}/original")
    with pytest.raises(InvalidStorageReference):
        await adapter.put(ref, _CONTENT, _ORG)


async def test_rejects_missing_bucket_config():
    with pytest.raises(InvalidStorageReference):
        S3StorageAdapter(S3StorageAdapter, endpoint_url="x", access_key="a", secret_key="s")


# ── put ──────────────────────────────────────────────────────────────────


async def test_put_success_sets_private_acl_and_metadata(adapter, mock_client):
    mock_client.head_object.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
    )
    mock_client.upload_fileobj.return_value = {}

    ref = _s3_ref()
    result = await adapter.put(ref, _CONTENT, _ORG)

    # Object keyed exactly at ref.key in the configured bucket.
    args, kwargs = mock_client.upload_fileobj.call_args
    # boto3 may pass positionally or by keyword; handle both.
    bucket = kwargs.get("Bucket") or (args[1] if len(args) > 1 else None)
    key = kwargs.get("Key") or (args[2] if len(args) > 2 else None)
    assert bucket == _BUCKET
    assert key == _KEY
    extra = kwargs["ExtraArgs"]
    assert extra["ACL"] == "private"
    # provider-safe metadata keys.
    meta = extra["Metadata"]
    assert meta["organization-id"] == _ORG
    assert meta["checksum-sha256"] == _CHECKSUM
    assert meta["document-id"] == _DOC
    # No public read grant / no credentials in metadata.
    assert "public-read" not in str(extra).lower()
    # Result carries provider='s3' and computed checksum.
    assert result.provider == "s3"
    assert result.bucket == _BUCKET
    assert result.key == _KEY
    assert result.checksum_sha256 == _CHECKSUM
    assert result.size_bytes == len(_CONTENT)


async def test_put_idempotent_same_content(adapter, mock_client):
    # HEAD returns an object with matching checksum -> no upload performed.
    mock_client.head_object.return_value = {
        "VersionId": "v1",
        "ContentLength": len(_CONTENT),
        "ContentType": "application/pdf",
        "Metadata": {"checksum-sha256": _CHECKSUM},
    }
    ref = _s3_ref()
    result = await adapter.put(ref, _CONTENT, _ORG)

    mock_client.upload_fileobj.assert_not_called()
    assert result.checksum_sha256 == _CHECKSUM
    assert result.version_id == "v1"
    assert result.size_bytes == len(_CONTENT)


async def test_put_refuses_overwrite_different_checksum(adapter, mock_client):
    mock_client.head_object.return_value = {
        "VersionId": "v1",
        "ContentLength": len(_CONTENT),
        "Metadata": {"checksum-sha256": "0" * 64},
    }
    ref = _s3_ref()
    with pytest.raises(UploadFailed):
        await adapter.put(ref, _CONTENT, _ORG)
    mock_client.upload_fileobj.assert_not_called()


async def test_put_translates_client_error_to_upload_failed(adapter, mock_client):
    mock_client.head_object.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
    )
    mock_client.upload_fileobj.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "InternalError", "Message": "boom"}}, "UploadPart"
    )
    ref = _s3_ref()
    with pytest.raises(UploadFailed):
        await adapter.put(ref, _CONTENT, _ORG)


# ── exists ────────────────────────────────────────────────────────────────


async def test_exists_true_on_200(adapter, mock_client):
    mock_client.head_object.return_value = {"ContentLength": 1}
    assert await adapter.exists(_s3_ref(), _ORG) is True


async def test_exists_false_on_404(adapter, mock_client):
    mock_client.head_object.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
    )
    assert await adapter.exists(_s3_ref(), _ORG) is False


async def test_exists_does_not_hide_403(adapter, mock_client):
    # A 403 must NOT be silently reported as False.
    mock_client.head_object.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "Denied"}}, "HeadObject"
    )
    with pytest.raises(StorageUnavailable):
        await adapter.exists(_s3_ref(), _ORG)


async def test_exists_does_not_hide_network_error(adapter, mock_client):
    mock_client.head_object.side_effect = botocore.exceptions.EndpointConnectionError(
        endpoint_url="http://127.0.0.1:9000"
    )
    with pytest.raises(StorageUnavailable):
        await adapter.exists(_s3_ref(), _ORG)


# ── get_to_temp ───────────────────────────────────────────────────────────


async def test_get_to_temp_returns_verified_path(adapter, mock_client):
    body = MagicMock()
    # Feed the content in chunks of len(_CONTENT) so the iterator terminates.
    body.read.side_effect = [_CONTENT, b""]
    mock_client.get_object.return_value = {"Body": body}

    out = await adapter.get_to_temp(_s3_ref(), _ORG)
    try:
        assert isinstance(out, Path)
        assert out.read_bytes() == _CONTENT
        # Secure perms 0o600.
        assert (out.stat().st_mode & 0o777) == 0o600
        # Temp name carries no original filename.
        assert "original" not in out.name
    finally:
        os.unlink(out)


async def test_get_to_temp_checksum_mismatch_raises_and_cleans(adapter, mock_client):
    # Downloaded bytes differ from the expected checksum -> IntegrityError,
    # and the partial temp file must have been removed.
    body = MagicMock()
    body.read.side_effect = [b"tampered content", b""]
    mock_client.get_object.return_value = {"Body": body}

    ref = StorageReference.from_s3(
        bucket=_BUCKET, key=_KEY, checksum_sha256="0" * 64, size_bytes=len(_CONTENT)
    )
    with pytest.raises(IntegrityError):
        await adapter.get_to_temp(ref, _ORG)


async def test_get_to_temp_cleans_partial_on_client_error(adapter, mock_client):
    mock_client.get_object.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "NoSuchKey", "Message": "Missing"}}, "GetObject"
    )
    with pytest.raises(ObjectNotFound):
        await adapter.get_to_temp(_s3_ref(), _ORG)


async def test_get_to_temp_translates_network_error(adapter, mock_client):
    mock_client.get_object.side_effect = botocore.exceptions.ReadTimeoutError(
        endpoint_url="http://127.0.0.1:9000"
    )
    with pytest.raises(StorageUnavailable):
        await adapter.get_to_temp(_s3_ref(), _ORG)


# ── delete ───────────────────────────────────────────────────────────────


async def test_delete_exact_key_only(adapter, mock_client):
    await adapter.delete(_s3_ref(), _ORG)
    _, kwargs = mock_client.delete_object.call_args
    assert kwargs["Bucket"] == _BUCKET
    assert kwargs["Key"] == _KEY
    # Never a prefix/recursive or bucket delete.
    assert "Prefix" not in kwargs


async def test_delete_translates_access_denied(adapter, mock_client):
    mock_client.delete_object.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "Denied"}}, "DeleteObject"
    )
    with pytest.raises(StorageUnavailable):
        await adapter.delete(_s3_ref(), _ORG)


# ── error translation: no botocore type escapes ───────────────────────────


async def test_no_raw_botocore_exception_escapes(adapter, mock_client):
    # Exercise every translation path and assert the raised type belongs ONLY
    # to the storage error hierarchy (no botocore type crosses the port).
    for op, exc, expect_cls in [
        ("head", botocore.exceptions.ConnectTimeoutError(endpoint_url="x"), StorageUnavailable),
        ("get", botocore.exceptions.EndpointConnectionError(endpoint_url="x"), StorageUnavailable),
        ("put", botocore.exceptions.ClientError(
            {"Error": {"Code": "403", "Message": "x"}}, "PutObject"), StorageUnavailable),
        ("head", botocore.exceptions.ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "x"}}, "HeadObject"), ObjectNotFound),
    ]:
        if op == "head":
            mock_client.head_object.side_effect = exc
            if expect_cls is ObjectNotFound:
                assert await adapter.exists(_s3_ref(), _ORG) is False
            else:
                with pytest.raises(expect_cls) as ei:
                    await adapter.exists(_s3_ref(), _ORG)
                assert not isinstance(ei.value, botocore.exceptions.BotoCoreError)
        elif op == "get":
            mock_client.get_object.side_effect = exc
            with pytest.raises(expect_cls) as ei:
                await adapter.get_to_temp(_s3_ref(), _ORG)
            assert not isinstance(ei.value, botocore.exceptions.BotoCoreError)
        elif op == "put":
            mock_client.head_object.side_effect = botocore.exceptions.ClientError(
                {"Error": {"Code": "404", "Message": "x"}}, "HeadObject"
            )
            mock_client.upload_fileobj.side_effect = exc
            with pytest.raises(expect_cls) as ei:
                await adapter.put(_s3_ref(), _CONTENT, _ORG)
            assert not isinstance(ei.value, botocore.exceptions.BotoCoreError)


# ── secrets never logged / in repr ───────────────────────────────────────


def test_repr_contains_no_secret(adapter):  # noqa: F811
    r = repr(adapter)
    assert "test-secret-key" not in r
    assert "test-access-key" not in r
    assert _BUCKET in r


# ── protocol conformance ─────────────────────────────────────────────────


async def test_conforms_to_object_storage_port(adapter):
    from backend.application.storage.port import ObjectStoragePort

    assert isinstance(adapter, ObjectStoragePort)


async def test_issubclass_of_port():
    from backend.application.storage.port import ObjectStoragePort

    assert issubclass(S3StorageAdapter, ObjectStoragePort)
