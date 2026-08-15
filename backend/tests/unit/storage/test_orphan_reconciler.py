"""P3b — orphan reconciler runtime (DRY-RUN ONLY) unit tests.

Hermetic suite (no network, no MinIO, no PostgreSQL — the storage port, the
canonical DB cross-check and the clock are fakes). Covers:

* ``ObjectStoragePort.head_object`` contract (new P3b port method).
* S3 adapter HEAD (mocked boto3): metadata passthrough, 404 -> ObjectNotFound,
  denial/network -> StorageUnavailable, tenant-prefix validation.
* Local adapter HEAD: fails closed ("head not supported for local provider").
* ``OrphanReconciler`` classification: candidate (age >= 24h), eligible
  (age >= 7d), boundary cases, invalid metadata, too-young, vanished object,
  NOT-candidate when a canonical DB record exists (incl. FD-11 archived).
* FAIL-CLOSED: DB error / list error / head error abort the org
  (errors_total++, zero delete decisions, no classification from unknown
  state); org-resolution failure fails the whole run.
* DRY-RUN zero mutation: delete is never invoked, deleted_total stays 0.
* Hard-delete gate: dry_run=False + hard_delete_enabled=True is the ONLY way
  a delete call can occur (P3c path); contradictory construction raises.
* Idempotent repeated runs; canonical metrics; CLI parsing + main() wiring.
* ``DocumentIntakeChecker`` SQL shape (no status filter — FD-11) and
  fail-closed error translation.

Run: PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend \
     .venv/bin/python -m pytest tests/unit/storage/ -q
"""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import get_type_hints

import botocore
import pytest

from backend.application.storage.errors import (
    InvalidStorageReference,
    ObjectNotFound,
    StorageError,
    StorageUnavailable,
)
from backend.application.storage.port import ObjectStoragePort
from backend.application.storage.reference import StorageObjectSummary
from backend.infrastructure.storage.local import LocalStorageAdapter
from backend.infrastructure.storage.reconciler import (
    ORPHAN_CANDIDATE_TOTAL,
    ORPHAN_DELETED_TOTAL,
    ORPHAN_ELIGIBLE_TOTAL,
    ORPHAN_ERRORS_TOTAL,
    ORPHAN_LAST_SUCCESS_TIMESTAMP,
    ORPHAN_SCAN_TOTAL,
    DocumentIntakeChecker,
    OrphanMetrics,
    OrphanReconciler,
    ReconcilerDBError,
    ReconcilerError,
    build_parser,
    main,
)
from backend.infrastructure.storage.s3 import S3StorageAdapter

# ── shared constants / helpers ─────────────────────────────────────────────

_ORG = "org-1"
_ORG_2 = "org-2"
_KEY = f"organizations/{_ORG}/documents/doc-1/original"
_KEY_2 = f"organizations/{_ORG}/documents/doc-2/original"
_CHECKSUM = hashlib.sha256(b"payload").hexdigest()
_NOW = datetime(2026, 8, 15, 12, 0, 0, tzinfo=timezone.utc)

# Sentinel: distinguishes "use age-derived default" from "explicitly None".
_MISSING_LM = object()

_BUCKET = "realtoros-private"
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


def _meta(doc_id: str = "doc-1", org: str = _ORG, checksum: str = _CHECKSUM) -> dict:
    return {
        "document-id": doc_id,
        "organization-id": org,
        "checksum-sha256": checksum,
    }


def _summary(
    age: timedelta = timedelta(days=30),
    key: str = _KEY,
    last_modified: datetime | None | object = _MISSING_LM,
) -> StorageObjectSummary:
    lm: datetime | None
    if last_modified is _MISSING_LM:
        lm = _NOW - age
    else:
        lm = last_modified  # type: ignore[assignment]
    return StorageObjectSummary(key=key, size_bytes=10, last_modified=lm)


# ── fakes ──────────────────────────────────────────────────────────────────


class FakeStorage:
    """Duck-typed ObjectStoragePort — records calls, never touches the network."""

    def __init__(
        self,
        pages=None,
        meta: dict | None = None,
        *,
        head_error: Exception | None = None,
        list_error: Exception | None = None,
        default_age: timedelta = timedelta(days=30),
    ) -> None:
        self.pages = list(pages or [])
        self.meta = dict(meta or {})  # key -> metadata dict
        self.head_error = head_error
        self.list_error = list_error
        self.default_age = default_age
        self.deleted_keys: list[str] = []
        self.head_calls: list[tuple[str, str]] = []
        self.list_calls: list[tuple[str, int]] = []

    async def list_objects(self, org_id: str, *, prefix: str | None = None, page_size: int = 1000):
        self.list_calls.append((org_id, page_size))
        if self.list_error:
            raise self.list_error
        for page in self.pages:
            yield page

    async def head_object(self, key: str, org_id: str) -> StorageObjectSummary:
        self.head_calls.append((key, org_id))
        if self.head_error:
            raise self.head_error
        meta = self.meta.get(key)
        if meta is None:
            raise ObjectNotFound(f"object vanished: {key}")
        return StorageObjectSummary(
            key=key,
            size_bytes=10,
            last_modified=_NOW - self.default_age,
            metadata=dict(meta),
        )

    async def delete(self, ref, org_id: str) -> None:
        self.deleted_keys.append(ref.key)


class FakeDB:
    """Fake canonical ``document_intake`` cross-checker."""

    def __init__(
        self,
        exists: bool | Callable[[str, str], bool] = True,
        orgs=None,
        error: Exception | None = None,
    ) -> None:
        self._exists = exists  # bool or callable(key, doc_id) -> bool
        self.orgs = list(orgs or [])
        self.error = error
        self.queries: list[tuple[str, str]] = []

    def record_exists(self, storage_key: str, document_id: str) -> bool:
        self.queries.append((storage_key, document_id))
        if self.error:
            raise self.error
        if callable(self._exists):
            return self._exists(storage_key, document_id)
        return self._exists

    def resolve_all_org_ids(self) -> list[str]:
        if self.error:
            raise self.error
        return list(self.orgs)


def _reconciler(storage: FakeStorage, db: FakeDB, **kw) -> OrphanReconciler:
    kw.setdefault("now", lambda: _NOW)
    return OrphanReconciler(storage, db, OrphanMetrics(), **kw)


# ═══════════════════════════════════════════════════════════════════════════
# Port contract: head_object (P3b)
# ═══════════════════════════════════════════════════════════════════════════


def test_port_has_head_object_async_method():
    assert hasattr(ObjectStoragePort, "head_object")
    assert inspect.iscoroutinefunction(ObjectStoragePort.head_object)


def test_port_head_object_signature():
    sig = inspect.signature(ObjectStoragePort.head_object)
    params = sig.parameters
    assert "key" in params, "head_object must take the observed object key"
    assert "org_id" in params, "head_object must take trusted org_id (FD-07)"
    hints = get_type_hints(ObjectStoragePort.head_object)
    assert hints["return"] is StorageObjectSummary


def test_port_head_object_no_provider_specific_types():
    hints = get_type_hints(ObjectStoragePort.head_object)
    for ann in hints.values():
        if isinstance(ann, type):
            assert not ann.__module__.startswith(
                ("boto3", "botocore", "minio", "aioboto3")
            ), f"port references provider type: {ann}"


# ═══════════════════════════════════════════════════════════════════════════
# S3 adapter: head_object (mocked boto3)
# ═══════════════════════════════════════════════════════════════════════════


@pytest.fixture
def s3_client(monkeypatch):
    from unittest.mock import MagicMock

    client = MagicMock()
    monkeypatch.setattr("boto3.client", lambda *a, **k: client)
    return client


@pytest.fixture
def adapter(s3_client) -> S3StorageAdapter:
    return S3StorageAdapter(_CFG)


@pytest.mark.asyncio
async def test_s3_head_object_returns_metadata(adapter, s3_client):
    s3_client.head_object.return_value = {
        "ContentLength": 123,
        "LastModified": datetime(2026, 8, 1, tzinfo=timezone.utc),
        "VersionId": "v9",
        "Metadata": {"document-id": "doc-1", "organization-id": _ORG, "checksum-sha256": "abc"},
    }
    summary = await adapter.head_object(_KEY, _ORG)
    assert summary.key == _KEY
    assert summary.size_bytes == 123
    assert summary.version_id == "v9"
    assert summary.metadata["document-id"] == "doc-1"
    assert summary.metadata["organization-id"] == _ORG
    s3_client.head_object.assert_called_once_with(Bucket=_BUCKET, Key=_KEY)


@pytest.mark.asyncio
async def test_s3_head_object_empty_metadata_is_none(adapter, s3_client):
    s3_client.head_object.return_value = {"ContentLength": 1, "Metadata": {}}
    summary = await adapter.head_object(_KEY, _ORG)
    assert summary.metadata is None


@pytest.mark.asyncio
async def test_s3_head_object_missing_object_not_found(adapter, s3_client):
    s3_client.head_object.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "NoSuchKey", "Message": "missing"}}, "HeadObject"
    )
    with pytest.raises(ObjectNotFound):
        await adapter.head_object(_KEY, _ORG)


@pytest.mark.asyncio
async def test_s3_head_object_access_denied_storage_unavailable(adapter, s3_client):
    s3_client.head_object.side_effect = botocore.exceptions.ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "denied"}}, "HeadObject"
    )
    with pytest.raises(StorageUnavailable):
        await adapter.head_object(_KEY, _ORG)


@pytest.mark.asyncio
async def test_s3_head_object_network_error_storage_unavailable(adapter, s3_client):
    s3_client.head_object.side_effect = botocore.exceptions.EndpointConnectionError(
        endpoint_url="http://127.0.0.1:9000"
    )
    with pytest.raises(StorageUnavailable):
        await adapter.head_object(_KEY, _ORG)


@pytest.mark.asyncio
async def test_s3_head_object_validation_fail_closed(adapter, s3_client):
    with pytest.raises(InvalidStorageReference):
        await adapter.head_object("", _ORG)
    with pytest.raises(InvalidStorageReference):
        await adapter.head_object(_KEY, "")
    # Tenant-prefix escape is rejected before any SDK call.
    with pytest.raises(InvalidStorageReference):
        await adapter.head_object("organizations/other-org/documents/d/original", _ORG)
    s3_client.head_object.assert_not_called()


@pytest.mark.asyncio
async def test_local_head_object_not_supported(local_adapter):
    with pytest.raises(StorageUnavailable) as ei:
        await local_adapter.head_object(_KEY, _ORG)
    assert "head not supported for local provider" in str(ei.value)


@pytest.fixture
def local_adapter(tmp_path) -> LocalStorageAdapter:
    return LocalStorageAdapter(allowed_roots=[tmp_path])


# ═══════════════════════════════════════════════════════════════════════════
# Reconciler: candidate / eligible classification
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_candidate_when_age_ge_grace_and_db_absent():
    storage = FakeStorage(pages=[[_summary(age=timedelta(hours=25))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])

    assert result.status == "success"
    assert result.scan_total == 1
    assert result.candidate_total == 1
    assert result.eligible_total == 0
    assert result.deleted_total == 0
    assert result.errors_total == 0
    assert result.last_success_timestamp is not None
    assert storage.deleted_keys == []
    assert db.queries == [(_KEY, "doc-1")]


@pytest.mark.asyncio
async def test_candidate_boundary_exactly_grace_period():
    storage = FakeStorage(pages=[[_summary(age=timedelta(hours=24))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])
    assert result.candidate_total == 1


@pytest.mark.asyncio
async def test_not_candidate_just_below_grace_period():
    storage = FakeStorage(
        pages=[[_summary(age=timedelta(hours=23, minutes=59))]], meta={_KEY: _meta()}
    )
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])
    assert result.scan_total == 1
    assert result.candidate_total == 0
    # Too young: no DB cross-check was even attempted.
    assert db.queries == []


@pytest.mark.asyncio
async def test_eligible_when_candidate_age_ge_7_days():
    storage = FakeStorage(pages=[[_summary(age=timedelta(days=7))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])

    assert result.candidate_total == 1
    assert result.eligible_total == 1
    assert result.deleted_total == 0  # DRY-RUN: eligible but never deleted
    assert storage.deleted_keys == []


@pytest.mark.asyncio
async def test_eligible_boundary_exactly_7_days():
    storage = FakeStorage(pages=[[_summary(age=timedelta(days=7))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])
    assert result.eligible_total == 1


@pytest.mark.asyncio
async def test_candidate_not_eligible_below_7_days():
    storage = FakeStorage(
        pages=[[_summary(age=timedelta(days=6, hours=23))]], meta={_KEY: _meta()}
    )
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])
    assert result.candidate_total == 1
    assert result.eligible_total == 0


@pytest.mark.asyncio
async def test_not_candidate_when_canonical_record_exists():
    storage = FakeStorage(pages=[[_summary()]], meta={_KEY: _meta()})
    db = FakeDB(exists=True)  # any status — incl. UPLOADED/ANALYZED/READY
    result = await _reconciler(storage, db).run(org_ids=[_ORG])
    assert result.scan_total == 1
    assert result.candidate_total == 0
    assert db.queries == [(_KEY, "doc-1")]


@pytest.mark.asyncio
async def test_not_candidate_when_document_archived_fd11():
    """FD-11: archived/logically-deleted docs keep their row — NEVER candidates.

    The canonical cross-check treats ANY matching row (any status) as
    'exists'; the reconciler itself never inspects status, so an archived
    document can never be classified as an orphan (physical cleanup of
    logically-deleted documents is the FD-11 worker's job).
    """
    storage = FakeStorage(pages=[[_summary(age=timedelta(days=90))]], meta={_KEY: _meta()})
    db = FakeDB(exists=True)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])
    assert result.candidate_total == 0
    assert result.eligible_total == 0
    assert result.deleted_total == 0


@pytest.mark.asyncio
async def test_not_candidate_when_metadata_invalid():
    cases = [
        _meta(checksum="not-a-sha256"),           # malformed checksum
        _meta(checksum=""),                       # missing checksum
        _meta(doc_id=""),                         # missing document id
        _meta(org="other-org"),                   # metadata org != scanned org
        {},                                      # no metadata at all
    ]
    for meta in cases:
        storage = FakeStorage(pages=[[_summary()]], meta={_KEY: meta})
        db = FakeDB(exists=False)
        result = await _reconciler(storage, db).run(org_ids=[_ORG])
        assert result.scan_total == 1
        assert result.candidate_total == 0, f"classified with metadata {meta!r}"
        assert db.queries == [], "no DB cross-check for invalid metadata"


@pytest.mark.asyncio
async def test_not_candidate_when_last_modified_missing():
    storage = FakeStorage(
        pages=[[_summary(last_modified=None)]], meta={_KEY: _meta()}
    )
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])
    assert result.scan_total == 1
    assert result.candidate_total == 0
    assert db.queries == []


@pytest.mark.asyncio
async def test_not_candidate_when_object_vanished_between_list_and_head():
    storage = FakeStorage(pages=[[_summary()]], meta={})  # head raises ObjectNotFound
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])
    assert result.scan_total == 1
    assert result.candidate_total == 0
    assert result.errors_total == 0  # vanished object is a skip, NOT an error
    assert result.status == "success"


# ═══════════════════════════════════════════════════════════════════════════
# FAIL-CLOSED
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_fail_closed_on_db_error_no_classification_no_deletes():
    storage = FakeStorage(pages=[[_summary()]], meta={_KEY: _meta()})
    db = FakeDB(exists=False, error=ReconcilerDBError("db down"))
    result = await _reconciler(storage, db).run(org_ids=[_ORG])

    assert result.errors_total == 1
    assert result.candidate_total == 0  # never classified from unknown DB state
    assert result.eligible_total == 0
    assert result.deleted_total == 0
    assert storage.deleted_keys == []
    assert result.status == "failed"
    assert result.last_success_timestamp is None  # no clean run


@pytest.mark.asyncio
async def test_fail_closed_db_error_aborts_org_continues_next_org():
    key_2 = f"organizations/{_ORG_2}/documents/doc-2/original"
    storage = FakeStorage(
        pages=[
            [_summary(age=timedelta(days=30), key=_KEY)],
            [_summary(age=timedelta(days=30), key=key_2)],
        ],
        meta={_KEY: _meta(), key_2: _meta(doc_id="doc-2", org=_ORG_2)},
    )

    def _exists_with_error(key: str, doc_id: str) -> bool:
        # Org-2 cross-check succeeds (no error); org-1 fails.
        if key.startswith(f"organizations/{_ORG_2}/"):
            return False
        raise ReconcilerDBError("db down")

    db = FakeDB(exists=_exists_with_error)

    result = await _reconciler(storage, db).run(org_ids=[_ORG, _ORG_2])

    assert result.status == "partial"  # one org aborted, one scanned
    assert result.errors_total == 1
    # Org-1 object was NEVER classified (its DB check failed); only org-2's
    # object became a candidate.
    assert result.candidate_total == 1
    assert result.deleted_total == 0
    assert storage.deleted_keys == []


@pytest.mark.asyncio
async def test_fail_closed_on_list_error_aborts_org():
    storage = FakeStorage(
        pages=[[_summary()]],
        meta={_KEY: _meta()},
        list_error=StorageUnavailable("s3 unreachable"),
    )
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])

    assert result.errors_total == 1
    assert result.scan_total == 0
    assert result.candidate_total == 0
    assert result.status == "failed"
    assert result.last_success_timestamp is None


@pytest.mark.asyncio
async def test_fail_closed_on_head_error_aborts_org():
    storage = FakeStorage(
        pages=[[_summary()]],
        meta={_KEY: _meta()},
        head_error=StorageUnavailable("head denied"),
    )
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])

    assert result.errors_total == 1
    assert result.candidate_total == 0  # no classification from unknown storage
    assert result.status == "failed"
    assert result.deleted_total == 0


@pytest.mark.asyncio
async def test_fail_closed_on_org_resolution_db_error():
    storage = FakeStorage(pages=[[]], meta={})
    db = FakeDB(orgs=[], error=ReconcilerDBError("db down"))
    result = await _reconciler(storage, db).run(org_ids=None)

    assert result.status == "failed"
    assert result.errors_total == 1
    assert result.scan_total == 0
    assert result.candidate_total == 0
    assert result.org_ids == ()
    assert storage.list_calls == []  # nothing was scanned


@pytest.mark.asyncio
async def test_all_orgs_scope_resolved_from_db():
    storage = FakeStorage(pages=[[_summary()]], meta={_KEY: _meta()})
    db = FakeDB(orgs=[_ORG], exists=False)
    result = await _reconciler(storage, db).run(org_ids=None)
    assert result.org_ids == (_ORG,)
    assert result.scan_total == 1
    assert result.candidate_total == 1
    assert result.status == "success"


# ═══════════════════════════════════════════════════════════════════════════
# DRY-RUN zero mutation / hard-delete gate
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_dry_run_zero_mutation_even_for_eligible_objects():
    storage = FakeStorage(pages=[[_summary(age=timedelta(days=30))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)
    reconciler = _reconciler(storage, db)  # dry_run=True is the default
    result = await reconciler.run(org_ids=[_ORG])

    assert result.eligible_total == 1
    assert result.deleted_total == 0
    assert storage.deleted_keys == []  # PROOF: zero delete calls


@pytest.mark.asyncio
async def test_no_dry_run_without_hard_delete_still_zero_mutation():
    storage = FakeStorage(pages=[[_summary(age=timedelta(days=30))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)
    reconciler = _reconciler(storage, db, dry_run=False, hard_delete_enabled=False)
    result = await reconciler.run(org_ids=[_ORG])

    assert result.eligible_total == 1
    assert result.deleted_total == 0
    assert storage.deleted_keys == []  # hard delete is DISABLED — no mutation


@pytest.mark.asyncio
async def test_hard_delete_gated_path_deletes_eligible_orphans():
    """The ONLY configuration that can delete — P3c path, dead in P3b by default."""
    storage = FakeStorage(pages=[[_summary(age=timedelta(days=30))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)
    reconciler = _reconciler(
        storage,
        db,
        dry_run=False,
        hard_delete_enabled=True,
        bucket=_BUCKET,
    )
    result = await reconciler.run(org_ids=[_ORG])

    assert result.eligible_total == 1
    assert result.deleted_total == 1
    assert storage.deleted_keys == [_KEY]


def test_hard_delete_requires_no_dry_run():
    with pytest.raises(ValueError):
        OrphanReconciler(
            FakeStorage(), FakeDB(), OrphanMetrics(),
            dry_run=True, hard_delete_enabled=True,
        )


def test_hard_delete_requires_bucket():
    with pytest.raises(ValueError):
        OrphanReconciler(
            FakeStorage(), FakeDB(), OrphanMetrics(),
            dry_run=False, hard_delete_enabled=True, bucket=None,
        )


@pytest.mark.asyncio
async def test_dry_run_proves_zero_mutation_even_with_db_errors():
    """Even a failing run mutates nothing."""
    storage = FakeStorage(pages=[[_summary(age=timedelta(days=30))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False, error=ReconcilerDBError("db down"))
    result = await _reconciler(storage, db).run(org_ids=[_ORG])
    assert result.errors_total == 1
    assert storage.deleted_keys == []
    assert result.deleted_total == 0


# ═══════════════════════════════════════════════════════════════════════════
# Idempotency / restart-safety
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_repeated_runs_are_idempotent_with_fresh_metrics():
    storage = FakeStorage(pages=[[_summary(age=timedelta(days=30))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)

    r1 = await _reconciler(storage, db).run(org_ids=[_ORG])
    r2 = await _reconciler(storage, db).run(org_ids=[_ORG])

    for field in (
        "scan_total", "candidate_total", "eligible_total",
        "deleted_total", "errors_total", "status",
    ):
        assert getattr(r1, field) == getattr(r2, field), f"{field} differs across runs"
    assert r1.org_ids == r2.org_ids == (_ORG,)


@pytest.mark.asyncio
async def test_same_metrics_instance_counts_accumulate_cleanly():
    storage = FakeStorage(pages=[[_summary(age=timedelta(days=30))]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)
    metrics = OrphanMetrics()
    reconciler = OrphanReconciler(storage, db, metrics, now=lambda: _NOW)

    await reconciler.run(org_ids=[_ORG])
    assert metrics.scan_total == 1 and metrics.candidate_total == 1

    # Second run over identical state: counters accumulate (counter semantics),
    # no crash, no hidden state — restart-safe.
    await reconciler.run(org_ids=[_ORG])
    assert metrics.scan_total == 2
    assert metrics.candidate_total == 2
    assert metrics.deleted_total == 0
    assert metrics.errors_total == 0


# ═══════════════════════════════════════════════════════════════════════════
# Canonical metrics
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_canonical_metrics_incremented_correctly():
    key_2 = f"organizations/{_ORG}/documents/doc-2/original"
    storage = FakeStorage(
        pages=[
            [
                _summary(age=timedelta(days=30), key=_KEY),    # eligible
                _summary(age=timedelta(days=30), key=key_2),   # eligible
                _summary(age=timedelta(hours=25), key=f"organizations/{_ORG}/documents/doc-3/original"),  # candidate only
                _summary(age=timedelta(hours=1)),              # too young -> skip
            ]
        ],
        meta={
            _KEY: _meta(),
            key_2: _meta(doc_id="doc-2"),
            "organizations/org-1/documents/doc-3/original": _meta(doc_id="doc-3"),
        },
    )
    db = FakeDB(exists=False)
    result = await _reconciler(storage, db).run(org_ids=[_ORG])

    assert result.scan_total == 4
    assert result.candidate_total == 3
    assert result.eligible_total == 2
    assert result.deleted_total == 0
    assert result.errors_total == 0


def test_metrics_snapshot_only_canonical_names():
    metrics = OrphanMetrics()
    metrics.increment_scan()
    metrics.increment_candidate()
    metrics.increment_eligible()
    metrics.increment_errors()
    metrics.set_last_success(123.0)

    snap = metrics.snapshot()
    assert set(snap["counters"]) == {
        ORPHAN_SCAN_TOTAL,
        ORPHAN_CANDIDATE_TOTAL,
        ORPHAN_ELIGIBLE_TOTAL,
        ORPHAN_ERRORS_TOTAL,
    }
    assert ORPHAN_DELETED_TOTAL not in snap["counters"]  # never incremented in dry-run
    assert snap["gauges"].get(ORPHAN_LAST_SUCCESS_TIMESTAMP) == 123.0
    # No org/document/key/user identifiers anywhere in metric names.
    for name in list(snap["counters"]) + list(snap["gauges"]):
        assert "org" not in name.split("_")[-2:]


@pytest.mark.asyncio
async def test_last_success_timestamp_not_advanced_by_failed_run():
    storage = FakeStorage(pages=[[_summary()]], meta={_KEY: _meta()})
    db = FakeDB(exists=False)
    metrics = OrphanMetrics()
    reconciler = OrphanReconciler(storage, db, metrics, now=lambda: _NOW)

    clean = await reconciler.run(org_ids=[_ORG])
    assert clean.status == "success"
    first_success = clean.last_success_timestamp
    assert first_success is not None

    db.error = ReconcilerDBError("db down")
    failed = await reconciler.run(org_ids=[_ORG])
    assert failed.status == "failed"
    # last_success keeps the previous clean-run value — not updated.
    assert failed.last_success_timestamp == first_success
    assert metrics.last_success_timestamp == first_success


# ═══════════════════════════════════════════════════════════════════════════
# DocumentIntakeChecker (SQL shape + fail-closed translation)
# ═══════════════════════════════════════════════════════════════════════════


class _FakeCursor:
    def __init__(self, result) -> None:
        self._result = result
        self.sql = None
        self.params = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.sql = sql
        self.params = params

    def fetchone(self):
        return self._result

    def fetchall(self):
        return self._result or []


class _FakeConn:
    def __init__(self, cursor: _FakeCursor) -> None:
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def close(self):
        pass


def _patch_psycopg2(
    monkeypatch,
    cursor: _FakeCursor | None = None,
    connect_error: Exception | None = None,
):
    import psycopg2 as real_psycopg2

    def fake_connect(dsn, **kwargs):
        if connect_error:
            raise connect_error
        assert cursor is not None
        return _FakeConn(cursor)

    monkeypatch.setattr(real_psycopg2, "connect", fake_connect)
    return real_psycopg2


def test_checker_query_matches_by_key_or_document_id_no_status_filter(monkeypatch):
    cursor = _FakeCursor(result=(1,))
    _patch_psycopg2(monkeypatch, cursor=cursor)

    checker = DocumentIntakeChecker("postgresql://u:***@localhost/db")
    assert checker.record_exists(_KEY, "doc-1") is True

    sql = cursor.sql or ""
    assert "storage_provider = 's3' AND storage_key = %s" in sql
    assert "document_id = %s" in sql
    assert "status" not in sql, (
        "FD-11: the cross-check MUST NOT filter by status — archived / "
        "logically-deleted rows still protect their objects from orphan "
        "classification"
    )
    assert cursor.params == (_KEY, "doc-1")


def test_checker_returns_false_when_no_row(monkeypatch):
    cursor = _FakeCursor(result=None)
    _patch_psycopg2(monkeypatch, cursor=cursor)
    checker = DocumentIntakeChecker("postgresql://u:***@localhost/db")
    assert checker.record_exists(_KEY, "doc-1") is False


def test_checker_fail_closed_on_connection_error(monkeypatch):
    _patch_psycopg2(
        monkeypatch,
        connect_error=ConnectionError("network unreachable"),
    )
    checker = DocumentIntakeChecker("postgresql://u:***@localhost/db")
    with pytest.raises(ReconcilerDBError):
        checker.record_exists(_KEY, "doc-1")


def test_checker_fail_closed_on_query_error(monkeypatch):
    class _BoomCursor(_FakeCursor):
        def execute(self, sql, params=None):
            raise RuntimeError("query failed")

    _patch_psycopg2(monkeypatch, cursor=_BoomCursor(result=None))
    checker = DocumentIntakeChecker("postgresql://u:***@localhost/db")
    with pytest.raises(ReconcilerDBError):
        checker.record_exists(_KEY, "doc-1")


def test_checker_resolve_all_org_ids_scope(monkeypatch):
    cursor = _FakeCursor(result=[("org-1",), ("org-2",)])
    _patch_psycopg2(monkeypatch, cursor=cursor)
    checker = DocumentIntakeChecker("postgresql://u:***@localhost/db")
    assert checker.resolve_all_org_ids() == ["org-1", "org-2"]
    assert "storage_provider = 's3'" in (cursor.sql or "")


def test_checker_repr_masks_dsn():
    checker = DocumentIntakeChecker("postgresql://user:supersecret@localhost/db")
    assert "supersecret" not in repr(checker)
    assert "<masked>" in repr(checker)


# ═══════════════════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════════════════


def test_cli_defaults_to_dry_run():
    args = build_parser().parse_args([])
    assert args.dry_run is True


def test_cli_explicit_dry_run_flag():
    args = build_parser().parse_args(["--dry-run"])
    assert args.dry_run is True


def test_cli_no_dry_run_flag():
    args = build_parser().parse_args(["--no-dry-run"])
    assert args.dry_run is False


def test_cli_org_scope_repeatable():
    args = build_parser().parse_args(["--org", "org-a", "--org", "org-b"])
    assert args.org == ["org-a", "org-b"]
    assert build_parser().parse_args([]).org == []


def test_cli_page_size():
    args = build_parser().parse_args(["--page-size", "50"])
    assert args.page_size == 50
    assert build_parser().parse_args([]).page_size == 1000


def test_cli_hard_delete_not_exposed_in_p3b():
    # P3b: hard delete is DISABLED — the CLI must reject any delete switch.
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--hard-delete"])


def test_cli_main_wires_and_runs_dry_run(monkeypatch, capsys):
    class FakeSettings:
        DATABASE_SYNC_URL = "postgresql://u:p@localhost/db"
        STORAGE_S3_ENDPOINT = "http://127.0.0.1:9000"
        STORAGE_S3_BUCKET = _BUCKET
        STORAGE_S3_ACCESS_KEY = "ak"
        STORAGE_S3_SECRET_KEY = "sk"
        STORAGE_S3_REGION = "us-east-1"
        STORAGE_S3_CONNECT_TIMEOUT = 5
        STORAGE_S3_READ_TIMEOUT = 30
        STORAGE_S3_MAX_ATTEMPTS = 3

    class CliFakeAdapter(FakeStorage):
        def __init__(self, config=None, **kw):
            super().__init__(
                pages=[[_summary(age=timedelta(days=30))]],
                meta={_KEY: _meta()},
            )

    class CliFakeDB:
        """Stub the real psycopg2 checker — the CLI must never touch the DB here."""

        def __init__(self, dsn, **kw):
            self.dsn = dsn

        def record_exists(self, storage_key: str, document_id: str) -> bool:
            return False

        def resolve_all_org_ids(self) -> list[str]:
            return []

    monkeypatch.setattr("backend.config.Settings", FakeSettings)
    monkeypatch.setattr("backend.infrastructure.storage.s3.S3StorageAdapter", CliFakeAdapter)
    monkeypatch.setattr(
        "backend.infrastructure.storage.reconciler.DocumentIntakeChecker", CliFakeDB
    )

    rc = main(["--dry-run", "--org", _ORG])

    assert rc == 0
    out = capsys.readouterr().out
    assert "status=success" in out
    assert "dry_run=True" in out
    assert "candidate_total=1" in out
    assert "deleted_total=0" in out


def test_cli_main_returns_1_on_failed_run(monkeypatch):
    class FakeSettings:
        DATABASE_SYNC_URL = "postgresql://u:p@localhost/db"
        STORAGE_S3_ENDPOINT = "http://127.0.0.1:9000"
        STORAGE_S3_BUCKET = _BUCKET
        STORAGE_S3_ACCESS_KEY = "ak"
        STORAGE_S3_SECRET_KEY = "sk"
        STORAGE_S3_REGION = "us-east-1"
        STORAGE_S3_CONNECT_TIMEOUT = 5
        STORAGE_S3_READ_TIMEOUT = 30
        STORAGE_S3_MAX_ATTEMPTS = 3

    class FailingAdapter(FakeStorage):
        def __init__(self, config=None, **kw):
            super().__init__(
                pages=[[_summary()]],
                meta={_KEY: _meta()},
                list_error=StorageUnavailable("s3 unreachable"),
            )

    monkeypatch.setattr("backend.config.Settings", FakeSettings)
    monkeypatch.setattr("backend.infrastructure.storage.s3.S3StorageAdapter", FailingAdapter)

    rc = main(["--dry-run", "--org", _ORG])
    assert rc == 1
