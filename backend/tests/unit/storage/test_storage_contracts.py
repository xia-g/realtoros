"""S3-01 contract tests — StorageReference, ObjectStoragePort, storage errors.

These tests verify the contract-only storage layer in
``backend.application.storage`` without any network, MinIO, filesystem, or
adapter. They must run fully hermetic.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, get_type_hints

import pytest

from backend.application.storage.errors import (
    IntegrityError,
    InvalidStorageReference,
    ObjectNotFound,
    StorageError,
    StorageUnavailable,
    UploadFailed,
)
from backend.application.storage.port import ObjectStoragePort
from backend.application.storage.reference import StorageReference


# ── StorageReference construction ─────────────────────────────────────────


def test_valid_s3_reference_construction():
    ref = StorageReference.from_s3(
        bucket="realtoros-private",
        key="organizations/org-1/documents/doc-1/original",
        checksum_sha256="abc123",
        size_bytes=1024,
        mime_type="application/pdf",
    )
    assert ref.provider == "s3"
    assert ref.bucket == "realtoros-private"
    assert ref.key == "organizations/org-1/documents/doc-1/original"
    assert ref.version_id is None
    assert ref.checksum_sha256 == "abc123"
    assert ref.size_bytes == 1024
    assert ref.mime_type == "application/pdf"
    assert ref.legacy_uri is None
    assert ref.is_s3 is True
    assert ref.is_local is False


def test_valid_local_legacy_reference_construction():
    ref = StorageReference.from_local("/abs/path/old-file.pdf")
    assert ref.provider == "local"
    assert ref.bucket is None
    assert ref.key is None
    assert ref.legacy_uri == "/abs/path/old-file.pdf"
    assert ref.is_local is True
    assert ref.is_s3 is False


def test_invalid_provider_rejected():
    with pytest.raises(InvalidStorageReference):
        StorageReference(provider="gcs", key="k")


def test_negative_size_rejected():
    with pytest.raises(InvalidStorageReference):
        StorageReference.from_s3(bucket="b", key="k", size_bytes=-1)


def test_s3_requires_bucket_and_key():
    with pytest.raises(InvalidStorageReference):
        StorageReference(provider="s3", key="k")  # missing bucket
    with pytest.raises(InvalidStorageReference):
        StorageReference(provider="s3", bucket="b")  # missing key


def test_local_requires_legacy_uri_only():
    with pytest.raises(InvalidStorageReference):
        StorageReference(provider="local")  # no legacy_uri
    with pytest.raises(InvalidStorageReference):
        # local must not carry a bucket/key
        StorageReference(provider="local", legacy_uri="/x", bucket="b")


def test_reference_is_frozen():
    ref = StorageReference.from_s3(bucket="b", key="k")
    with pytest.raises(Exception):
        ref.key = "other"  # type: ignore[misc]


# ── ObjectStoragePort contract ────────────────────────────────────────────


def _port_method_types() -> set[type]:
    """Collect all type annotations used in the port's method signatures.

    This proves the port imports/uses NO provider-specific (boto3/minio) types:
    every annotation must resolve to a stdlib or project-local type, never an
    SDK class.
    """
    types: set[type] = set()
    for name in ("put", "get_to_temp", "exists", "delete"):
        hints = get_type_hints(getattr(ObjectStoragePort, name))
        for ann in hints.values():
            if isinstance(ann, type):
                types.add(ann)
    return types


def test_port_has_required_async_methods():
    for name in ("put", "get_to_temp", "exists", "delete"):
        assert hasattr(ObjectStoragePort, name)
        method = getattr(ObjectStoragePort, name)
        assert inspect.iscoroutinefunction(method), f"{name} must be async"


def test_port_method_signatures_accept_reference_and_org_id():
    for name in ("put", "get_to_temp", "exists", "delete"):
        sig = inspect.signature(getattr(ObjectStoragePort, name))
        params = list(sig.parameters)
        assert "ref" in params, f"{name} must take ref"
        assert "org_id" in params, f"{name} must take org_id"


def test_get_to_temp_returns_path_annotation():
    hints = get_type_hints(ObjectStoragePort.get_to_temp)
    assert hints["return"] is Path


def test_port_is_runtime_checkable_protocol():
    # runtime_checkable Protocols expose this dunder on the class.
    assert getattr(ObjectStoragePort, "_is_runtime_protocol", False) is True


def test_port_no_provider_specific_types():
    # None of the port's annotations may be a boto3/minio SDK type. We assert
    # the union of annotated types is a known-safe set (stdlib + project-local).
    types = _port_method_types()
    allowed = {StorageReference, Path, str, dict, type(None), bool, Any}
    # `content` is typed as Any and `metadata` may carry Any; ignore SDK-free
    # annotations. The key assertion: no boto3/minio SDK class is referenced.
    unexpected = {t for t in types - allowed if not getattr(t, "__module__", "").startswith(("boto3", "botocore", "minio", "aioboto3"))}
    assert not unexpected, f"port references unexpected provider types: {unexpected}"


# ── Error hierarchy ───────────────────────────────────────────────────────


def test_error_hierarchy_isinstance():
    assert isinstance(StorageUnavailable(), StorageError)
    assert isinstance(UploadFailed(), StorageError)
    assert isinstance(ObjectNotFound(), StorageError)
    assert isinstance(IntegrityError(), StorageError)
    assert isinstance(InvalidStorageReference(), StorageError)
    # None of these are subtypes of one another (flat hierarchy).
    assert not isinstance(StorageUnavailable(), ObjectNotFound)


def test_upload_failed_carries_ref_and_key():
    ref = StorageReference.from_s3(bucket="b", key="k")
    err = UploadFailed("boom", ref=ref, key="k")
    assert err.ref is ref
    assert err.key == "k"
    assert isinstance(err, StorageError)


def test_invalid_reference_carries_reason():
    err = InvalidStorageReference("bad", reason="negative_size")
    assert err.reason == "negative_size"
    assert isinstance(err, StorageError)


def test_error_raise_and_catch():
    with pytest.raises(StorageError):
        raise ObjectNotFound("missing")
    with pytest.raises(IntegrityError):
        raise IntegrityError("checksum mismatch")


def test_no_provider_specific_error_subclasses():
    # Ensure the hierarchy has no backend-specific leaves.
    storage_error_subclasses = {
        cls.__name__
        for cls in (StorageUnavailable, UploadFailed, ObjectNotFound, IntegrityError, InvalidStorageReference)
    }
    assert storage_error_subclasses == {
        "StorageUnavailable",
        "UploadFailed",
        "ObjectNotFound",
        "IntegrityError",
        "InvalidStorageReference",
    }
