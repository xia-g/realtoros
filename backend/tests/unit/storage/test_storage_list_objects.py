"""P3a — bounded / paginated / streamed ``list_objects`` unit tests.

Covers the new ``ObjectStoragePort.list_objects`` contract (FD-04 reconciler
input) end to end:

* Port contract: async listing method, signature, no provider types.
* ``StorageObjectSummary`` value object (frozen, validated).
* S3StorageAdapter: mocked-boto3 ListObjectsV2 pagination — 2 pages,
  bounded MaxKeys, tenant-prefix enforcement, empty result, error ->
  StorageUnavailable, and PROOF that listing is streamed lazily page-by-page
  (never a whole-bucket load).
* LocalStorageAdapter: contract exists and fails closed ("list not supported
  for local provider").

No network, no MinIO, no real filesystem beyond hermetic temp roots.
"""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import get_origin, get_type_hints
from unittest.mock import MagicMock

import botocore
import pytest

from backend.application.storage.errors import (
    InvalidStorageReference,
    StorageError,
    StorageUnavailable,
)
from backend.application.storage.port import ObjectStoragePort
from backend.application.storage.reference import StorageObjectSummary
from backend.infrastructure.storage.local import LocalStorageAdapter
from backend.infrastructure.storage.s3 import S3StorageAdapter

_BUCKET = "realtoros-private"
_ORG = "org-1"
_TENANT_PREFIX = f"organizations/{_ORG}/documents/"
_T1 = datetime(2026, 8, 15, 12, 0, 0, tzinfo=timezone.utc)
_T2 = datetime(2026, 8, 15, 12, 5, 0, tzinfo=timezone.utc)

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

_ITEM_1 = {"Key": f"{_TENANT_PREFIX}doc-a/original", "Size": 100, "LastModified": _T1}
_ITEM_2 = {
    "Key": f"{_TENANT_PREFIX}doc-b/original",
    "Size": 200,
    "LastModified": _T2,
    "VersionId": "v-2",
}
_ITEM_3 = {"Key": f"{_TENANT_PREFIX}doc-c/original", "Size": 300, "LastModified": _T2}


@pytest.fixture
def mock_client(monkeypatch):
    """Replace boto3.client with a MagicMock and return the mock."""
    client = MagicMock()
    monkeypatch.setattr("boto3.client", lambda *a, **k: client)
    return client


@pytest.fixture
def adapter(mock_client) -> S3StorageAdapter:
    return S3StorageAdapter(_CFG)


@pytest.fixture
def local_adapter(tmp_path) -> LocalStorageAdapter:
    return LocalStorageAdapter(allowed_roots=[tmp_path])


# ── Port contract ─────────────────────────────────────────────────────────


def test_port_has_list_objects_async_method():
    assert hasattr(ObjectStoragePort, "list_objects")
    # The port declares an async method (implementations stream via an async
    # generator; the protocol method itself is a coroutine function).
    assert inspect.iscoroutinefunction(ObjectStoragePort.list_objects)


def test_port_list_objects_signature():
    sig = inspect.signature(ObjectStoragePort.list_objects)
    params = sig.parameters
    assert "org_id" in params, "list_objects must take trusted org_id (FD-07)"
    assert params["prefix"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["page_size"].kind is inspect.Parameter.KEYWORD_ONLY
    assert params["prefix"].default is None
    assert params["page_size"].default == 1000
    # Return is an async iterator of PAGES, not a plain list.
    hints = get_type_hints(ObjectStoragePort.list_objects)
    assert get_origin(hints["return"]) is AsyncIterator
    assert "StorageObjectSummary" in str(hints["return"])


def test_port_list_objects_no_provider_specific_types():
    # Same invariant as the other port methods: no boto3/minio type may leak
    # into the list_objects annotation.
    hints = get_type_hints(ObjectStoragePort.list_objects)
    for ann in hints.values():
        if isinstance(ann, type):
            assert not ann.__module__.startswith(
                ("boto3", "botocore", "minio", "aioboto3")
            ), f"port references provider type: {ann}"


# ── StorageObjectSummary value object ─────────────────────────────────────


def test_summary_construction_with_all_fields():
    s = StorageObjectSummary(
        key=f"{_TENANT_PREFIX}doc-a/original",
        size_bytes=100,
        last_modified=_T1,
        version_id="v-1",
        metadata={"document-id": "doc-a"},
    )
    assert s.key == f"{_TENANT_PREFIX}doc-a/original"
    assert s.size_bytes == 100
    assert s.last_modified == _T1
    assert s.version_id == "v-1"
    assert s.metadata == {"document-id": "doc-a"}


def test_summary_defaults_are_nullable():
    s = StorageObjectSummary(key=f"{_TENANT_PREFIX}doc-a/original")
    assert s.size_bytes == 0
    assert s.last_modified is None
    assert s.version_id is None
    assert s.metadata is None


def test_summary_is_frozen():
    s = StorageObjectSummary(key=f"{_TENANT_PREFIX}doc-a/original")
    with pytest.raises(Exception):
        s.key = "other"  # type: ignore[misc]


def test_summary_rejects_empty_key():
    with pytest.raises(InvalidStorageReference):
        StorageObjectSummary(key="")


def test_summary_rejects_negative_size():
    with pytest.raises(InvalidStorageReference):
        StorageObjectSummary(key=f"{_TENANT_PREFIX}doc-a/original", size_bytes=-1)


# ── S3 adapter: happy path + field mapping ────────────────────────────────


@pytest.mark.asyncio
async def test_s3_list_objects_single_page_fields(adapter, mock_client):
    mock_client.list_objects_v2.return_value = {
        "IsTruncated": False,
        "Contents": [_ITEM_1, _ITEM_2],
    }

    pages = [page async for page in adapter.list_objects(_ORG, page_size=1000)]

    assert len(pages) == 1
    assert [s.key for s in pages[0]] == [_ITEM_1["Key"], _ITEM_2["Key"]]
    s1, s2 = pages[0]
    assert s1.size_bytes == 100
    assert s1.last_modified == _T1
    assert s1.version_id is None  # absent from the S3 response -> None
    assert s1.metadata is None  # ListObjectsV2 has no metadata (P3b adds HEAD)
    assert s2.size_bytes == 200
    assert s2.version_id == "v-2"  # passthrough when the response carries it

    # Exactly one bounded ListObjectsV2 call for the configured bucket.
    mock_client.list_objects_v2.assert_called_once()
    kwargs = mock_client.list_objects_v2.call_args.kwargs
    assert kwargs["Bucket"] == _BUCKET
    assert kwargs["Prefix"] == _TENANT_PREFIX
    assert kwargs["MaxKeys"] == 1000
    assert "ContinuationToken" not in kwargs


@pytest.mark.asyncio
async def test_s3_list_objects_paginates_two_pages(adapter, mock_client):
    mock_client.list_objects_v2.side_effect = [
        {"IsTruncated": True, "NextContinuationToken": "tok-1", "Contents": [_ITEM_1]},
        {"IsTruncated": False, "Contents": [_ITEM_2, _ITEM_3]},
    ]

    pages = [page async for page in adapter.list_objects(_ORG, page_size=2)]

    assert len(pages) == 2
    assert [s.key for s in pages[0]] == [_ITEM_1["Key"]]
    assert [s.key for s in pages[1]] == [_ITEM_2["Key"], _ITEM_3["Key"]]

    calls = mock_client.list_objects_v2.call_args_list
    assert len(calls) == 2
    # First page: no token. Second page: continuation token threaded through.
    assert "ContinuationToken" not in calls[0].kwargs
    assert calls[1].kwargs["ContinuationToken"] == "tok-1"
    assert calls[1].kwargs["Prefix"] == _TENANT_PREFIX
    assert calls[1].kwargs["MaxKeys"] == 2


@pytest.mark.asyncio
async def test_s3_list_objects_streams_lazily_page_by_page(adapter, mock_client):
    """PROOF of no whole-bucket load: pages are fetched on demand.

    Advancing the async iterator one step must trigger exactly ONE
    ListObjectsV2 call; the second page is only fetched when the consumer
    asks for it — nothing is accumulated eagerly.
    """
    mock_client.list_objects_v2.side_effect = [
        {"IsTruncated": True, "NextContinuationToken": "tok-1", "Contents": [_ITEM_1]},
        {"IsTruncated": False, "Contents": [_ITEM_2]},
    ]

    gen = adapter.list_objects(_ORG, page_size=2)

    page1 = await gen.__anext__()
    assert [s.key for s in page1] == [_ITEM_1["Key"]]
    assert mock_client.list_objects_v2.call_count == 1, (
        "first page must be fetched alone — the second page must NOT be "
        "pre-fetched eagerly"
    )

    page2 = await gen.__anext__()
    assert [s.key for s in page2] == [_ITEM_2["Key"]]
    assert mock_client.list_objects_v2.call_count == 2

    with pytest.raises(StopAsyncIteration):
        await gen.__anext__()
    assert mock_client.list_objects_v2.call_count == 2, (
        "end of stream must not trigger further calls"
    )


# ── S3 adapter: bounded MaxKeys / tenant prefix ───────────────────────────


@pytest.mark.asyncio
async def test_s3_list_objects_bounded_max_keys_every_call(adapter, mock_client):
    mock_client.list_objects_v2.side_effect = [
        {"IsTruncated": True, "NextContinuationToken": "tok-1", "Contents": [_ITEM_1]},
        {"IsTruncated": False, "Contents": [_ITEM_2]},
    ]

    _ = [page async for page in adapter.list_objects(_ORG, page_size=7)]

    for call in mock_client.list_objects_v2.call_args_list:
        assert call.kwargs["MaxKeys"] == 7, "every page is bounded by MaxKeys"


@pytest.mark.asyncio
async def test_s3_list_objects_default_page_size_is_1000(adapter, mock_client):
    mock_client.list_objects_v2.return_value = {"IsTruncated": False, "Contents": []}
    _ = [page async for page in adapter.list_objects(_ORG)]
    assert mock_client.list_objects_v2.call_args.kwargs["MaxKeys"] == 1000


@pytest.mark.asyncio
async def test_s3_list_objects_tenant_prefix_derived_from_org_id(adapter, mock_client):
    mock_client.list_objects_v2.return_value = {"IsTruncated": False, "Contents": []}
    _ = [page async for page in adapter.list_objects("org-42")]
    assert mock_client.list_objects_v2.call_args.kwargs["Prefix"] == (
        "organizations/org-42/documents/"
    )


@pytest.mark.asyncio
async def test_s3_list_objects_extra_prefix_appended_after_tenant(adapter, mock_client):
    mock_client.list_objects_v2.return_value = {"IsTruncated": False, "Contents": []}
    _ = [page async for page in adapter.list_objects(_ORG, prefix="artifacts/")]
    assert mock_client.list_objects_v2.call_args.kwargs["Prefix"] == (
        f"{_TENANT_PREFIX}artifacts/"
    )


@pytest.mark.asyncio
async def test_s3_list_objects_prefix_cannot_escape_tenant_namespace(adapter, mock_client):
    # Even a hostile / absolute-style prefix stays INSIDE the tenant prefix.
    mock_client.list_objects_v2.return_value = {"IsTruncated": False, "Contents": []}
    _ = [page async for page in adapter.list_objects(_ORG, prefix="/../../etc")]
    prefix = mock_client.list_objects_v2.call_args.kwargs["Prefix"]
    assert prefix.startswith(_TENANT_PREFIX)


# ── S3 adapter: empty result / errors ─────────────────────────────────────


@pytest.mark.asyncio
async def test_s3_list_objects_empty_result_yields_no_pages(adapter, mock_client):
    mock_client.list_objects_v2.return_value = {"IsTruncated": False, "Contents": []}

    pages = [page async for page in adapter.list_objects(_ORG)]

    assert pages == []
    mock_client.list_objects_v2.assert_called_once()


@pytest.mark.asyncio
async def test_s3_list_objects_access_denied_storage_unavailable(adapter, mock_client):
    mock_client.list_objects_v2.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "Denied"}}, "ListObjectsV2"
    )
    with pytest.raises(StorageUnavailable) as ei:
        _ = [page async for page in adapter.list_objects(_ORG)]
    assert not isinstance(ei.value, botocore.exceptions.BotoCoreError)


@pytest.mark.asyncio
async def test_s3_list_objects_internal_error_storage_unavailable(adapter, mock_client):
    # A non-404/403 client error on a scan is an availability problem.
    mock_client.list_objects_v2.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "InternalError", "Message": "boom"}}, "ListObjectsV2"
    )
    with pytest.raises(StorageUnavailable) as ei:
        _ = [page async for page in adapter.list_objects(_ORG)]
    assert isinstance(ei.value, StorageError)
    assert not isinstance(ei.value, botocore.exceptions.BotoCoreError)


@pytest.mark.asyncio
async def test_s3_list_objects_missing_bucket_storage_unavailable(adapter, mock_client):
    # For LIST, a 404 (missing bucket) is an environment problem, NOT an
    # ObjectNotFound miss — the scan cannot proceed at all.
    mock_client.list_objects_v2.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "NoSuchBucket", "Message": "missing"}}, "ListObjectsV2"
    )
    with pytest.raises(StorageUnavailable):
        _ = [page async for page in adapter.list_objects(_ORG)]


@pytest.mark.asyncio
async def test_s3_list_objects_network_error_storage_unavailable(adapter, mock_client):
    mock_client.list_objects_v2.side_effect = botocore.exceptions.EndpointConnectionError(
        endpoint_url="http://127.0.0.1:9000"
    )
    with pytest.raises(StorageUnavailable):
        _ = [page async for page in adapter.list_objects(_ORG)]


@pytest.mark.asyncio
async def test_s3_list_objects_error_on_second_page_storage_unavailable(adapter, mock_client):
    # Failure mid-pagination: first page OK, second page raises -> the error
    # surfaces from the iterator, still translated.
    mock_client.list_objects_v2.side_effect = [
        {"IsTruncated": True, "NextContinuationToken": "tok-1", "Contents": [_ITEM_1]},
        botocore.exceptions.ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Denied"}}, "ListObjectsV2"
        ),
    ]
    with pytest.raises(StorageUnavailable):
        _ = [page async for page in adapter.list_objects(_ORG, page_size=2)]


# ── S3 adapter: argument validation (fail-closed, before any call) ────────


@pytest.mark.asyncio
async def test_s3_list_objects_missing_org_id_invalid_reference(adapter, mock_client):
    with pytest.raises(InvalidStorageReference):
        _ = [page async for page in adapter.list_objects("")]
    with pytest.raises(InvalidStorageReference):
        _ = [page async for page in adapter.list_objects(None)]  # type: ignore[arg-type]
    mock_client.list_objects_v2.assert_not_called()


@pytest.mark.asyncio
async def test_s3_list_objects_invalid_page_size_invalid_reference(adapter, mock_client):
    with pytest.raises(InvalidStorageReference):
        _ = [page async for page in adapter.list_objects(_ORG, page_size=0)]
    with pytest.raises(InvalidStorageReference):
        _ = [page async for page in adapter.list_objects(_ORG, page_size=-5)]
    mock_client.list_objects_v2.assert_not_called()


# ── Local adapter: contract exists, fails closed ──────────────────────────


@pytest.mark.asyncio
async def test_local_list_objects_not_supported(local_adapter):
    with pytest.raises(StorageUnavailable) as ei:
        await local_adapter.list_objects(_ORG)
    assert "list not supported for local provider" in str(ei.value)


@pytest.mark.asyncio
async def test_local_list_objects_missing_org_id_invalid_reference(local_adapter):
    with pytest.raises(InvalidStorageReference):
        await local_adapter.list_objects("")


@pytest.mark.asyncio
async def test_local_list_objects_invalid_page_size_invalid_reference(local_adapter):
    with pytest.raises(InvalidStorageReference):
        await local_adapter.list_objects(_ORG, page_size=0)


# ── Protocol conformance ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_adapters_conform_to_port_with_list_objects(adapter, local_adapter):
    assert isinstance(adapter, ObjectStoragePort)
    assert isinstance(local_adapter, ObjectStoragePort)
    # S3 implementation streams: it is an async generator function.
    assert inspect.isasyncgenfunction(S3StorageAdapter.list_objects)
    assert callable(local_adapter.list_objects)
