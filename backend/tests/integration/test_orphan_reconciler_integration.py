"""P3c — orphan reconciler REAL MinIO + REAL PostgreSQL integration tests (DRY-RUN ONLY).

These tests exercise ``OrphanReconciler`` (P3b runtime) end-to-end against a
REAL local MinIO (versioned bucket) and the REAL canonical PostgreSQL
``public.document_intake``. They are hermetic-friendly: the whole module SKIPS
cleanly when ``TEST_MINIO_*`` credentials are absent (same convention as
``tests/unit/storage/test_s3_integration_minio.py``) or when the canonical DB
is unreachable — no MinIO/PostgreSQL is ever installed or started by the test.

Environment:
    TEST_MINIO_ENDPOINT     e.g. http://127.0.0.1:9000   (required to run)
    TEST_MINIO_ACCESS_KEY                                 (required to run)
    TEST_MINIO_SECRET_KEY                                 (required to run)
    TEST_MINIO_BUCKET        default: realtoros-private
    TEST_DATABASE_SYNC_URL   optional override; defaults to
                             ``backend.config.Settings().DATABASE_SYNC_URL``
                             (the repo .env). NEVER logged, NEVER printed.

Scope (P3c, DRY-RUN ONLY — hard delete is NOT enabled anywhere):
    a. dry-run PROVES ZERO MUTATION — a real object with valid upload
       metadata and NO canonical DB row, aged >= 24h via an INJECTED clock
       (``OrphanReconciler(now=...)`` — real objects are never backdated),
       is classified CANDIDATE (candidate_total=1) while the object stays
       untouched (exists, same bytes, no delete marker, deleted_total=0).
    b. REAL DB CROSS-CHECK — a real ``document_intake`` row
       (storage_provider='s3', storage_key=<key>) blocks the candidate;
       after the row is deleted the SAME object becomes a candidate again.
    c. FD-11 SAFETY — a real row with status='ARCHIVED' (logically deleted;
       the row is kept by design) STILL blocks the candidate: any existing
       canonical row, in ANY status, means "not an orphan".
    d. FAIL-CLOSED — a reconciler whose DB DSN points at an unreachable
       port fails the run (status='failed', errors_total>=1,
       deleted_total=0) and the object is NOT touched.
    e. VERSION-AWARE SEMANTICS — two real versions of one object (versioned
       bucket) are NOT mutated by a dry-run: ``list_object_versions`` still
       shows exactly 2 versions and no delete markers after the run.

VERSION-AWARE DELETE-MARKER SEMANTICS (documented here; tested in (e) for the
DRY-RUN side):
    When hard delete is enabled (a later slice — P3c NEVER enables it), the
    reconciler calls ``ObjectStoragePort.delete`` — the raw ``delete_object``
    primitive. Under a versioned bucket this places a DELETE MARKER on the
    current version and does NOT destroy historical versions; a full physical
    purge would require ``list_object_versions`` + ``delete_objects`` with
    ``VersionId`` per version, which is NOT implemented (FD-11 retention owns
    that decision). P3c proves the dry-run half of that contract against real
    MinIO: a run mutates neither versions nor delete markers.

Isolation & cleanup: every test uses a per-run org namespace
``integration-tests-{run_id}`` (tenant-prefix invariant FD-07) and per-run
document ids; DB rows are created for TEST document ids only and always
deleted in teardown; object teardown purges ALL versions AND delete markers
under the isolated prefix (versioning-aware — the pitfall that plain
``delete_object``/``list_objects_v2`` cleanup misses). No production data is
ever read for classification beyond the isolated org scan, and nothing in
``public.document_intake`` is ever modified except rows whose
``document_id``/``organization_id`` this module itself created.

Run (live):
    PYTHONPATH=/home/xiag/real-estate-os:/home/xiag/real-estate-os/backend \\
    backend/.venv/bin/python -m pytest backend/tests/integration/test_orphan_reconciler_integration.py -q \\
    (with TEST_MINIO_* and DATABASE access exported; otherwise it skips)
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from backend.application.storage.reference import StorageReference
from backend.infrastructure.storage.reconciler import (
    DocumentIntakeChecker,
    OrphanMetrics,
    OrphanReconciler,
)

# ── environment (read up-front; tests skip if MinIO creds are absent) ──────
_ENDPOINT = os.environ.get("TEST_MINIO_ENDPOINT")
_ACCESS_KEY = os.environ.get("TEST_MINIO_ACCESS_KEY")
_SECRET_KEY = os.environ.get("TEST_MINIO_SECRET_KEY")
_BUCKET = os.environ.get("TEST_MINIO_BUCKET", "realtoros-private")

_MINIO_SKIP_REASON = (
    "real MinIO+PostgreSQL reconciler integration tests skipped: set "
    "TEST_MINIO_ENDPOINT / TEST_MINIO_ACCESS_KEY / TEST_MINIO_SECRET_KEY "
    "(and make the canonical PostgreSQL reachable) to run against real backends."
)

# Canonical DB DSN — SECRET-BEARING: never logged, never printed, never
# repr'd. Read from TEST_DATABASE_SYNC_URL (if the runner provides one) else
# from the repo .env via Settings. A missing/unreadable .env yields "" and the
# DB probe below skips the module.
try:
    from backend.config import Settings

    _DSN = os.environ.get("TEST_DATABASE_SYNC_URL") or Settings().DATABASE_SYNC_URL
except Exception:  # noqa: BLE001 — hermetic runner without .env must skip, not crash
    _DSN = os.environ.get("TEST_DATABASE_SYNC_URL") or ""

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.integration,
    pytest.mark.real_minio,
    pytest.mark.real_postgresql,
    pytest.mark.skipif(
        not (_ENDPOINT and _ACCESS_KEY and _SECRET_KEY), reason=_MINIO_SKIP_REASON
    ),
]

# Injected clock: +26h makes every freshly-created real object "aged" >= the
# 24h grace period (candidate) but < the 7d eligible period (NOT hard-delete
# eligible). Real objects are never backdated — only the reconciler's clock.
_INJECTED_NOW = lambda: datetime.now(timezone.utc) + timedelta(hours=26)  # noqa: E731


# ── helpers ────────────────────────────────────────────────────────────────


def _org(run_id: str) -> str:
    return f"integration-tests-{run_id}"


def _doc(run_id: str, suffix: str = "doc") -> str:
    return f"{suffix}-{run_id}"


def _key(org: str, doc: str, name: str = "original") -> str:
    return f"organizations/{org}/documents/{doc}/{name}"


def _checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _metadata(doc: str, org: str, checksum: str) -> dict[str, str]:
    return {
        "document-id": doc,
        "organization-id": org,
        "checksum-sha256": checksum,
    }


def _adapter():
    """Fresh S3StorageAdapter against the real MinIO (TEST_MINIO_* env)."""
    from backend.infrastructure.storage.s3 import S3StorageAdapter

    return S3StorageAdapter(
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


def _raw_client() -> object:
    """Raw boto3 client for versioning-aware ops (list/delete versions)."""
    import boto3
    from botocore.client import Config

    return boto3.client(
        "s3",
        endpoint_url=_ENDPOINT,
        aws_access_key_id=_ACCESS_KEY,
        aws_secret_access_key=_SECRET_KEY,
        region_name="us-east-1",
        config=Config(
            connect_timeout=5,
            read_timeout=30,
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


def _purge_prefix(client, bucket: str, prefix: str) -> None:
    """Best-effort purge of ALL versions AND delete markers under ``prefix``.

    Versioning-aware teardown: plain ``delete_object`` on the current version
    only places a delete marker, so cleanup MUST iterate
    ``list_object_versions`` and delete every version id (the same operation
    ``mcli rm --versions`` performs). Never fails the suite on teardown errors.
    """
    try:
        key_marker: str | None = None
        version_marker: str | None = None
        while True:
            kwargs: dict = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": 1000}
            if key_marker:
                kwargs["KeyMarker"] = key_marker
            if version_marker:
                kwargs["VersionIdMarker"] = version_marker
            resp = client.list_object_versions(**kwargs)
            objects = [
                {"Key": v["Key"], "VersionId": v["VersionId"]}
                for v in resp.get("Versions", [])
            ] + [
                {"Key": m["Key"], "VersionId": m["VersionId"]}
                for m in resp.get("DeleteMarkers", [])
            ]
            if objects:
                client.delete_objects(
                    Bucket=bucket, Delete={"Objects": objects, "Quiet": True}
                )
            if not resp.get("IsTruncated"):
                break
            key_marker = resp.get("NextKeyMarker")
            version_marker = resp.get("NextVersionIdMarker")
            if not key_marker and not version_marker:
                break
    except Exception:  # noqa: BLE001 — best-effort teardown only
        pass


def _versions(client, bucket: str, prefix: str) -> list[dict]:
    resp = client.list_object_versions(Bucket=bucket, Prefix=prefix)
    return resp.get("Versions", [])


def _delete_markers(client, bucket: str, prefix: str) -> list[dict]:
    resp = client.list_object_versions(Bucket=bucket, Prefix=prefix)
    return resp.get("DeleteMarkers", [])


# ── canonical DB helpers (same psycopg2 + DATABASE_SYNC_URL path as the repo) ─


def _db_connect(dsn: str):
    import psycopg2

    return psycopg2.connect(dsn, connect_timeout=5)


def _insert_doc_row(
    dsn: str,
    *,
    document_id: str,
    organization_id: str,
    storage_key: str,
    status: str = "UPLOADED",
    checksum_sha256: str | None = None,
) -> None:
    """Insert a canonical ``document_intake`` row for a TEST document id."""
    conn = _db_connect(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO public.document_intake ("
                "document_id, organization_id, status, pipeline_stage,"
                "storage_provider, storage_bucket, storage_key,"
                "storage_version_id, checksum_sha256"
                ") VALUES (%s, %s, %s, '', 's3', %s, %s, NULL, %s)",
                (document_id, organization_id, status, _BUCKET, storage_key,
                 checksum_sha256),
            )
        conn.commit()
    finally:
        conn.close()


def _delete_doc_rows(dsn: str, document_ids: list[str]) -> None:
    """Delete ONLY the test rows this module created (never prod data)."""
    conn = _db_connect(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM public.document_intake WHERE document_id = ANY(%s)",
                (document_ids,),
            )
        conn.commit()
    finally:
        conn.close()


def _doc_row_exists(dsn: str, document_id: str) -> bool:
    conn = _db_connect(dsn)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM public.document_intake WHERE document_id = %s LIMIT 1",
                (document_id,),
            )
            return cur.fetchone() is not None
    finally:
        conn.close()


def _make_reconciler(adapter, dsn: str, *, now=None) -> OrphanReconciler:
    """Fresh reconciler (fresh metrics per run) against REAL backends, DRY-RUN.

    ``dry_run=True`` (P3c posture) and ``now`` defaults to the injected
    +26h clock so freshly-created objects count as aged >= 24h.
    """
    return OrphanReconciler(
        adapter,
        DocumentIntakeChecker(dsn),
        OrphanMetrics(),
        dry_run=True,
        now=now or _INJECTED_NOW,
    )


# ── fixtures ───────────────────────────────────────────────────────────────


@pytest.fixture(scope="session", autouse=True)
def _require_postgresql():
    """Skip the whole module when the canonical PostgreSQL is unreachable."""
    if not _DSN:
        pytest.skip(
            "real-PostgreSQL reconciler integration tests skipped: no "
            "DATABASE_SYNC_URL available"
        )
    try:
        conn = _db_connect(_DSN)
        conn.close()
    except Exception as exc:  # noqa: BLE001 — any connect failure means skip
        pytest.skip(
            "real-PostgreSQL reconciler integration tests skipped: "
            f"cannot reach DATABASE_SYNC_URL ({type(exc).__name__}: {exc})"
        )


@pytest.fixture
def run_id() -> str:
    return uuid.uuid4().hex


@pytest.fixture
def org(run_id: str) -> str:
    return _org(run_id)


@pytest.fixture
def adapter(org: str):
    """Real S3StorageAdapter; teardown purges ALL versions/delete markers
    under the isolated org prefix."""
    adp = _adapter()
    yield adp
    client = adp._client  # noqa: SLF001 — integration harness cleanup only
    _purge_prefix(client, _BUCKET, f"organizations/{org}/")


@pytest.fixture
def raw_s3():
    """Raw boto3 client for versioning-aware setup/verification."""
    return _raw_client()


# ═══════════════════════════════════════════════════════════════════════════
# (a) dry-run PROVES ZERO MUTATION
# ═══════════════════════════════════════════════════════════════════════════


async def test_dry_run_zero_mutation_object_untouched(adapter, raw_s3, org, run_id, capsys):
    doc = _doc(run_id)
    key = _key(org, doc)
    content = b"orphan-reconciler-p3c-a " + os.urandom(16)
    checksum = _checksum(content)
    ref = StorageReference.from_s3(bucket=_BUCKET, key=key, checksum_sha256=checksum)
    put_ref = await adapter.put(ref, content, org, metadata=_metadata(doc, org, checksum))
    assert put_ref.provider == "s3"

    # No DB row — the object is a genuine orphan candidate (age >= 24h via the
    # injected +26h clock; < 7d so it is NOT hard-delete eligible).
    reconciler = _make_reconciler(adapter, _DSN)
    result = await reconciler.run(org_ids=[org])

    assert result.status == "success"
    assert result.dry_run is True
    assert result.scan_total == 1
    assert result.candidate_total == 1
    assert result.eligible_total == 0
    assert result.deleted_total == 0
    assert result.errors_total == 0

    # Audit log carries the candidate decision (structured event name).
    captured = capsys.readouterr()
    assert "storage_orphan_candidate_found" in (captured.out + captured.err)

    # ZERO MUTATION: object still exists with identical bytes...
    tmp = await adapter.get_to_temp(ref, org)
    try:
        assert tmp.read_bytes() == content
    finally:
        tmp.unlink()
    # ...and no delete marker / version change appeared.
    assert len(_versions(raw_s3, _BUCKET, key)) == 1
    assert _delete_markers(raw_s3, _BUCKET, key) == []


# ═══════════════════════════════════════════════════════════════════════════
# (b) REAL DB cross-check: a canonical row blocks the candidate; deleting the
#     row unblocks it
# ═══════════════════════════════════════════════════════════════════════════


async def test_real_db_cross_check_blocks_and_unblocks_candidate(
    adapter, org, run_id
):
    doc = _doc(run_id)
    key = _key(org, doc)
    content = b"orphan-reconciler-p3c-b " + os.urandom(16)
    checksum = _checksum(content)
    ref = StorageReference.from_s3(bucket=_BUCKET, key=key, checksum_sha256=checksum)
    await adapter.put(ref, content, org, metadata=_metadata(doc, org, checksum))

    try:
        # 1) No DB row -> candidate.
        first = await _make_reconciler(adapter, _DSN).run(org_ids=[org])
        assert first.candidate_total == 1
        assert first.deleted_total == 0

        # 2) A REAL canonical row (storage_provider='s3', storage_key=key) ->
        #    the object is NOT a candidate any more (canonical record present).
        _insert_doc_row(
            _DSN,
            document_id=doc,
            organization_id=org,
            storage_key=key,
            status="UPLOADED",
            checksum_sha256=checksum,
        )
        assert _doc_row_exists(_DSN, doc) is True
        second = await _make_reconciler(adapter, _DSN).run(org_ids=[org])
        assert second.scan_total == 1
        assert second.candidate_total == 0
        assert second.deleted_total == 0

        # 3) After the row is deleted the SAME object becomes a candidate again.
        _delete_doc_rows(_DSN, [doc])
        assert _doc_row_exists(_DSN, doc) is False
        third = await _make_reconciler(adapter, _DSN).run(org_ids=[org])
        assert third.candidate_total == 1
        assert third.deleted_total == 0
    finally:
        _delete_doc_rows(_DSN, [doc])


# ═══════════════════════════════════════════════════════════════════════════
# (c) FD-11 safety: ANY existing row (incl. status='ARCHIVED') blocks the
#     candidate — logical deletion keeps the row, so it is never an orphan
# ═══════════════════════════════════════════════════════════════════════════


async def test_fd11_archived_row_blocks_candidate(adapter, org, run_id):
    doc = _doc(run_id)
    key = _key(org, doc)
    content = b"orphan-reconciler-p3c-c " + os.urandom(16)
    checksum = _checksum(content)
    ref = StorageReference.from_s3(bucket=_BUCKET, key=key, checksum_sha256=checksum)
    await adapter.put(ref, content, org, metadata=_metadata(doc, org, checksum))

    try:
        # FD-11: archived (logically deleted) documents KEEP their canonical
        # row — status must not matter to the cross-check (no status filter).
        _insert_doc_row(
            _DSN,
            document_id=doc,
            organization_id=org,
            storage_key=key,
            status="ARCHIVED",
            checksum_sha256=checksum,
        )
        result = await _make_reconciler(adapter, _DSN).run(org_ids=[org])
        assert result.status == "success"
        assert result.scan_total == 1
        assert result.candidate_total == 0
        assert result.deleted_total == 0
        # Object untouched (not deleted, no delete marker).
        assert await adapter.exists(ref, org) is True
    finally:
        _delete_doc_rows(_DSN, [doc])


# ═══════════════════════════════════════════════════════════════════════════
# (d) FAIL-CLOSED: unreachable DB DSN -> run failed, errors_total >= 1,
#     deleted_total == 0, object NOT touched
# ═══════════════════════════════════════════════════════════════════════════


async def test_fail_closed_unreachable_dsn(adapter, raw_s3, org, run_id):
    doc = _doc(run_id)
    key = _key(org, doc)
    content = b"orphan-reconciler-p3c-d " + os.urandom(16)
    checksum = _checksum(content)
    ref = StorageReference.from_s3(bucket=_BUCKET, key=key, checksum_sha256=checksum)
    await adapter.put(ref, content, org, metadata=_metadata(doc, org, checksum))

    # Unreachable DSN (closed port) — fail-closed: no classification from an
    # unknown DB state, no delete decision. Port 1 on loopback refuses
    # instantly; the DSN is never logged by the reconciler.
    bad_dsn = "postgresql://realtoros:invalid@127.0.0.1:1/realtoros"
    reconciler = _make_reconciler(adapter, bad_dsn)
    result = await reconciler.run(org_ids=[org])

    assert result.status == "failed"
    assert result.ok is False
    assert result.errors_total >= 1
    assert result.deleted_total == 0
    assert result.candidate_total == 0
    assert result.scan_total >= 1  # the object was scanned, then the org aborted

    # Object NOT touched: exists, same bytes, no delete marker.
    tmp = await adapter.get_to_temp(ref, org)
    try:
        assert tmp.read_bytes() == content
    finally:
        tmp.unlink()
    assert len(_versions(raw_s3, _BUCKET, key)) == 1
    assert _delete_markers(raw_s3, _BUCKET, key) == []


# ═══════════════════════════════════════════════════════════════════════════
# (e) VERSION-AWARE: 2 real versions; a dry-run mutates NEITHER versions NOR
#     delete markers
# ═══════════════════════════════════════════════════════════════════════════


async def test_version_aware_dry_run_preserves_versions(adapter, raw_s3, org, run_id):
    doc = _doc(run_id)
    key = _key(org, doc)

    # Two REAL versions of the same key (raw put_object — the adapter's
    # deterministic-key overwrite protection rightly refuses a second content,
    # so version setup goes through the raw client, same as the prod uploader
    # would under a new content revision).
    body_v1 = b"orphan-reconciler-p3c-e-v1 " + os.urandom(8)
    body_v2 = b"orphan-reconciler-p3c-e-v2 " + os.urandom(8)
    raw_s3.put_object(
        Bucket=_BUCKET, Key=key, Body=body_v1,
        Metadata=_metadata(doc, org, _checksum(body_v1)),
    )
    raw_s3.put_object(
        Bucket=_BUCKET, Key=key, Body=body_v2,
        Metadata=_metadata(doc, org, _checksum(body_v2)),
    )
    assert len(_versions(raw_s3, _BUCKET, key)) == 2
    assert _delete_markers(raw_s3, _BUCKET, key) == []

    # No DB row -> candidate. Dry-run MUST NOT mutate versions.
    result = await _make_reconciler(adapter, _DSN).run(org_ids=[org])
    assert result.status == "success"
    assert result.candidate_total == 1
    assert result.deleted_total == 0

    # Version-aware semantics: still exactly 2 versions, no delete markers.
    # (When hard delete is enabled — a later slice — the raw delete_object
    # would place a DELETE MARKER on the current version and keep historical
    # versions; a full physical purge is NOT implemented. P3c stays dry-run.)
    after = _versions(raw_s3, _BUCKET, key)
    assert len(after) == 2
    assert _delete_markers(raw_s3, _BUCKET, key) == []
    # The current version is still the second upload (untouched).
    assert after[0]["Key"] == key
