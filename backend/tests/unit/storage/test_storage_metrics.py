"""S3-07C P1 — StorageMetrics + retryable classification + adapter call tests.

Hermetic unit tests (mocked boto3, no network) for:

1. ``StorageMetrics`` — canonical names (S3-06 test reference semantics),
   pre-seeded families, snapshot shape, label-less by construction,
   thread-safety (mirror AutomationMetrics).
2. Error-counter mapping (D3) — each ``StorageError`` type → its counters.
3. Retryable classification (decision (б)) — per-type and per-instance
   (``UploadFailed``).
4. Adapter call points (S3-07C P1 spec §5) — put / get_to_temp / exists /
   delete increment the right counters on success and on every translated
   failure path (mocked boto3).
5. Startup probe metrics (D5) — every outcome branch, strict no-op when
   writes OFF.
6. /metrics wiring — StorageMetrics is exporter-compatible and main.py's
   ``metric_sources`` includes the storage source.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import os
import tempfile
import threading
from pathlib import Path
from unittest.mock import MagicMock

import botocore
import pytest

from backend.application.storage.errors import (
    IntegrityError,
    InvalidStorageReference,
    ObjectNotFound,
    StorageError,
    StorageUnavailable,
    UploadFailed,
)
from backend.application.storage.reference import StorageReference
from backend.infrastructure.storage.metrics import (
    ALL_COUNTER_NAMES,
    ALL_DURATION_NAMES,
    STORAGE_CHECKSUM_MISMATCH_TOTAL,
    STORAGE_DB_WRITE_LATENCY_SECONDS,
    STORAGE_DB_WRITE_TOTAL,
    STORAGE_GET_LATENCY_SECONDS,
    STORAGE_GET_TOTAL,
    STORAGE_INTEGRITY_ERROR_TOTAL,
    STORAGE_OBJECT_NOT_FOUND_TOTAL,
    STORAGE_OCR_READ_LATENCY_SECONDS,
    STORAGE_OCR_READ_TOTAL,
    STORAGE_PIPELINE_COMPLETE_TOTAL,
    STORAGE_PROBE_FAILURE_TOTAL,
    STORAGE_PROBE_SUCCESS_TOTAL,
    STORAGE_PUT_LATENCY_SECONDS,
    STORAGE_PUT_TOTAL,
    STORAGE_READ_FAILURE_LATENCY_SECONDS,
    STORAGE_READ_FAILURE_TOTAL,
    STORAGE_RESOLVE_LATENCY_SECONDS,
    STORAGE_RESOLVE_TOTAL,
    STORAGE_UNAVAILABLE_TOTAL,
    STORAGE_UPLOAD_FAILED_TOTAL,
    StorageMetrics,
    storage_metrics,
)
from backend.infrastructure.storage.s3 import S3StorageAdapter

pytestmark = pytest.mark.asyncio

_BUCKET = "realtoros-private"
_ORG = "org-1"
_DOC = "doc-1"
_KEY = f"organizations/{_ORG}/documents/{_DOC}/original"
_CONTENT = b"private document bytes for storage metrics test"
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


def _s3_ref(bucket=_BUCKET, key=_KEY, checksum=_CHECKSUM):
    return StorageReference.from_s3(
        bucket=bucket, key=key, checksum_sha256=checksum, size_bytes=len(_CONTENT)
    )


# ============================================================================
# 1. StorageMetrics — canonical names, snapshot, label-less, thread-safety
# ============================================================================


class TestStorageMetricsBasics:
    def test_canonical_names_match_s3_06_test_reference(self):
        """The P1 names are EXACTLY the S3-06 test reference semantics
        (tests/integration/test_s3_06_e2e_failure.py)."""
        # counters from the test set
        assert STORAGE_PUT_TOTAL == "storage_put_total"
        assert STORAGE_GET_TOTAL == "storage_get_total"
        assert STORAGE_DB_WRITE_TOTAL == "storage_db_write_total"
        assert STORAGE_RESOLVE_TOTAL == "storage_resolve_total"
        assert STORAGE_OCR_READ_TOTAL == "storage_ocr_read_total"
        assert STORAGE_PIPELINE_COMPLETE_TOTAL == "storage_pipeline_complete_total"
        assert STORAGE_READ_FAILURE_TOTAL == "storage_read_failure_total"
        assert STORAGE_UNAVAILABLE_TOTAL == "storage_unavailable_total"
        assert STORAGE_CHECKSUM_MISMATCH_TOTAL == "storage_checksum_mismatch_total"
        # durations from the test set
        assert STORAGE_PUT_LATENCY_SECONDS == "storage_put_latency_seconds"
        assert STORAGE_GET_LATENCY_SECONDS == "storage_get_latency_seconds"
        assert STORAGE_DB_WRITE_LATENCY_SECONDS == "storage_db_write_latency_seconds"
        assert STORAGE_RESOLVE_LATENCY_SECONDS == "storage_resolve_latency_seconds"
        assert STORAGE_OCR_READ_LATENCY_SECONDS == "storage_ocr_read_latency_seconds"
        assert STORAGE_READ_FAILURE_LATENCY_SECONDS == "storage_read_failure_latency_seconds"
        # P1-new error counters
        assert STORAGE_INTEGRITY_ERROR_TOTAL == "storage_integrity_error_total"
        assert STORAGE_UPLOAD_FAILED_TOTAL == "storage_upload_failed_total"
        assert STORAGE_OBJECT_NOT_FOUND_TOTAL == "storage_object_not_found_total"
        # probe counters
        assert STORAGE_PROBE_SUCCESS_TOTAL == "storage_probe_success_total"
        assert STORAGE_PROBE_FAILURE_TOTAL == "storage_probe_failure_total"

    def test_no_orphan_or_gauge_names_carried_over(self):
        """P1 deliberately does NOT carry the orphan/reconciler families or the
        test gauges (P3 settled the orphan names; gauges are reconciler
        semantics)."""
        all_names = set(ALL_COUNTER_NAMES) | set(ALL_DURATION_NAMES)
        assert "storage_orphan_created_total" not in all_names
        assert "storage_orphan_cleanup_total" not in all_names
        assert "storage_orphan_scan_total" not in all_names
        assert "storage_pending_operations" not in all_names
        assert "storage_backlog_age_seconds" not in all_names
        # No retryable metric exists (P1 decision (б): classification is a
        # property of the error hierarchy, not a metric dimension).
        assert not any("retryable" in n for n in all_names)

    def test_families_pre_seeded_zero(self):
        m = StorageMetrics()
        snap = m.snapshot()
        # every canonical counter exists at 0 (so /metrics always shows the
        # full storage inventory, even with writes OFF)
        for name in ALL_COUNTER_NAMES:
            assert snap["counters"][name] == 0
        # every canonical duration exists with an empty sample set
        for name in ALL_DURATION_NAMES:
            assert name in snap["durations"]
            assert snap["durations"][name]["count"] == 0

    def test_increment_and_record_duration(self):
        m = StorageMetrics()
        m.increment(STORAGE_PUT_TOTAL)
        m.increment(STORAGE_PUT_TOTAL)
        m.increment("some_unknown_counter")
        m.record_duration(STORAGE_PUT_LATENCY_SECONDS, 0.15)
        m.record_duration(STORAGE_PUT_LATENCY_SECONDS, 0.25)
        assert m.counter(STORAGE_PUT_TOTAL) == 2
        assert m.counter("some_unknown_counter") == 1
        stats = m.duration_stats(STORAGE_PUT_LATENCY_SECONDS)
        assert stats["count"] == 2
        assert stats["avg"] == 0.2
        assert m.duration_samples(STORAGE_PUT_LATENCY_SECONDS) == [0.15, 0.25]

    def test_snapshot_shape(self):
        m = StorageMetrics()
        snap = m.snapshot()
        assert set(snap) == {"counters", "gauges", "durations"}
        assert isinstance(snap["counters"], dict)
        assert isinstance(snap["durations"], dict)

    def test_label_less_by_construction(self):
        """No label machinery exists: increment takes ONLY a name + value and
        there is no label dimension anywhere in the aggregator."""
        m = StorageMetrics()
        assert not hasattr(m, "labels")
        assert not hasattr(m, "label_allowlist")
        # the recording API has no label parameter
        import inspect

        sig = inspect.signature(m.increment)
        assert set(sig.parameters) == {"name", "value"}

    def test_thread_safety_concurrent_increments(self):
        m = StorageMetrics()
        n_threads, per_thread = 8, 500

        def _worker() -> None:
            for _ in range(per_thread):
                m.increment(STORAGE_GET_TOTAL)
                m.record_duration(STORAGE_GET_LATENCY_SECONDS, 0.01)

        with concurrent.futures.ThreadPoolExecutor(max_workers=n_threads) as pool:
            list(pool.map(lambda _: _worker(), range(n_threads)))
        assert m.counter(STORAGE_GET_TOTAL) == n_threads * per_thread
        assert m.duration_stats(STORAGE_GET_LATENCY_SECONDS)["count"] == n_threads * per_thread

    def test_thread_safety_concurrent_snapshot_and_increment(self):
        m = StorageMetrics()
        stop = threading.Event()
        errors: list[Exception] = []

        def _writer() -> None:
            while not stop.is_set():
                m.increment(STORAGE_PUT_TOTAL)
                m.record_duration(STORAGE_PUT_LATENCY_SECONDS, 0.01)

        def _reader() -> None:
            try:
                while not stop.is_set():
                    m.snapshot()
                    m.counter(STORAGE_PUT_TOTAL)
                    m.duration_samples(STORAGE_PUT_LATENCY_SECONDS)
            except Exception as exc:  # pragma: no cover - failure path
                errors.append(exc)
                stop.set()

        writers = [threading.Thread(target=_writer) for _ in range(4)]
        readers = [threading.Thread(target=_reader) for _ in range(2)]
        for t in writers + readers:
            t.start()
        import time as _time

        _time.sleep(0.1)
        stop.set()
        for t in writers + readers:
            t.join(timeout=5)
        assert not errors, f"concurrent snapshot/increment raised: {errors}"


# ============================================================================
# 2. Error-counter mapping (D3)
# ============================================================================


class TestRecordErrorMapping:
    @pytest.mark.parametrize(
        ("exc", "expected"),
        [
            (StorageUnavailable("x"), {STORAGE_UNAVAILABLE_TOTAL: 1}),
            (
                IntegrityError("checksum mismatch"),
                {STORAGE_CHECKSUM_MISMATCH_TOTAL: 1, STORAGE_INTEGRITY_ERROR_TOTAL: 1},
            ),
            (UploadFailed("x"), {STORAGE_UPLOAD_FAILED_TOTAL: 1}),
            (ObjectNotFound("x"), {STORAGE_OBJECT_NOT_FOUND_TOTAL: 1}),
        ],
    )
    def test_record_error_maps_each_type(self, exc, expected):
        m = StorageMetrics()
        m.record_error(exc)
        snap = m.snapshot()["counters"]
        for name, value in expected.items():
            assert snap[name] == value, f"{name} should be {value}"
        # exactly the mapped counters moved — nothing else
        moved = {n: v for n, v in snap.items() if v != 0}
        assert moved == expected

    def test_record_error_ignores_invalid_reference(self):
        """InvalidStorageReference is a caller bug — no counter exists for it
        in the P1 inventory and none is invented."""
        m = StorageMetrics()
        m.record_error(InvalidStorageReference("bad", reason="missing_key"))
        moved = {n: v for n, v in m.snapshot()["counters"].items() if v != 0}
        assert moved == {}

    def test_record_read_failure_counts_failure_plus_type(self):
        m = StorageMetrics()
        m.record_read_failure(1.5, IntegrityError("checksum mismatch"))
        snap = m.snapshot()["counters"]
        assert snap[STORAGE_READ_FAILURE_TOTAL] == 1
        assert snap[STORAGE_CHECKSUM_MISMATCH_TOTAL] == 1
        assert snap[STORAGE_INTEGRITY_ERROR_TOTAL] == 1
        assert m.duration_stats(STORAGE_READ_FAILURE_LATENCY_SECONDS)["count"] == 1
        assert m.duration_stats(STORAGE_READ_FAILURE_LATENCY_SECONDS)["avg"] == 1.5


# ============================================================================
# 3. Retryable classification (decision (б))
# ============================================================================


class TestRetryableClassification:
    def test_class_level_retryable_table(self):
        assert StorageUnavailable.retryable is True  # transient
        assert ObjectNotFound.retryable is False  # retry cannot create it
        assert IntegrityError.retryable is False  # retry cannot fix corrupt data
        assert InvalidStorageReference.retryable is False  # caller bug
        assert StorageError.retryable is False  # base default: no claim

    def test_upload_failed_retryable_per_instance(self):
        # default: do not claim retryability without evidence
        assert UploadFailed("plain").retryable is False
        # transient write failure: retryable
        assert UploadFailed("s3 put failed", retryable=True).retryable is True
        # overwrite refusal must be non-retryable (content differs)
        refusal = UploadFailed(
            "refusing to overwrite ... differing content", key=_KEY, retryable=False
        )
        assert refusal.retryable is False

    def test_instances_inherit_class_value(self):
        assert StorageUnavailable("network down").retryable is True
        assert ObjectNotFound("missing").retryable is False
        assert IntegrityError("mismatch").retryable is False

    def test_no_retryable_metric_dimension(self):
        """The classification is a property of the error, never a metric label
        or name (P1 decision (б)) — StorageMetrics has no label/retryable API."""
        m = StorageMetrics()
        assert not hasattr(m, "record_retryable")
        assert not any("retryable" in n for n in ALL_COUNTER_NAMES + ALL_DURATION_NAMES)


# ============================================================================
# 4. Adapter call points (mocked boto3)
# ============================================================================


@pytest.fixture
def mock_client(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr("boto3.client", lambda *a, **k: client)
    return client


@pytest.fixture
def fresh_metrics() -> StorageMetrics:
    return StorageMetrics()


@pytest.fixture
def adapter(mock_client, fresh_metrics) -> S3StorageAdapter:
    return S3StorageAdapter(_CFG, metrics=fresh_metrics)


class TestAdapterPutMetrics:
    async def test_put_success_counts_put_and_latency(self, adapter, fresh_metrics, mock_client):
        mock_client.head_object.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
        )
        mock_client.upload_fileobj.return_value = {}
        await adapter.put(_s3_ref(), _CONTENT, _ORG)
        assert fresh_metrics.counter(STORAGE_PUT_TOTAL) == 1
        assert fresh_metrics.duration_stats(STORAGE_PUT_LATENCY_SECONDS)["count"] == 1
        # no error counters
        assert fresh_metrics.counter(STORAGE_UPLOAD_FAILED_TOTAL) == 0
        assert fresh_metrics.counter(STORAGE_UNAVAILABLE_TOTAL) == 0

    async def test_put_idempotent_noop_counts_put(self, adapter, fresh_metrics, mock_client):
        mock_client.head_object.return_value = {
            "VersionId": "v1",
            "ContentLength": len(_CONTENT),
            "ContentType": "application/pdf",
            "Metadata": {"checksum-sha256": _CHECKSUM},
        }
        result = await adapter.put(_s3_ref(), _CONTENT, _ORG)
        assert result.version_id == "v1"
        mock_client.upload_fileobj.assert_not_called()
        assert fresh_metrics.counter(STORAGE_PUT_TOTAL) == 1

    async def test_put_overwrite_refusal_counts_upload_failed(
        self, adapter, fresh_metrics, mock_client
    ):
        mock_client.head_object.return_value = {
            "VersionId": "v1",
            "ContentLength": len(_CONTENT),
            "Metadata": {"checksum-sha256": "0" * 64},
        }
        with pytest.raises(UploadFailed) as ei:
            await adapter.put(_s3_ref(), _CONTENT, _ORG)
        assert ei.value.retryable is False  # overwrite refusal: never retryable
        assert fresh_metrics.counter(STORAGE_UPLOAD_FAILED_TOTAL) == 1
        assert fresh_metrics.counter(STORAGE_PUT_TOTAL) == 0

    async def test_put_client_error_counts_upload_failed_retryable(
        self, adapter, fresh_metrics, mock_client
    ):
        mock_client.head_object.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
        )
        mock_client.upload_fileobj.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "InternalError", "Message": "boom"}}, "UploadPart"
        )
        with pytest.raises(UploadFailed) as ei:
            await adapter.put(_s3_ref(), _CONTENT, _ORG)
        assert ei.value.retryable is True  # transient write failure
        assert fresh_metrics.counter(STORAGE_UPLOAD_FAILED_TOTAL) == 1
        assert fresh_metrics.counter(STORAGE_PUT_TOTAL) == 0

    async def test_put_network_error_counts_unavailable(
        self, adapter, fresh_metrics, mock_client
    ):
        mock_client.head_object.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
        )
        mock_client.upload_fileobj.side_effect = botocore.exceptions.EndpointConnectionError(
            endpoint_url="http://127.0.0.1:9000"
        )
        with pytest.raises(StorageUnavailable):
            await adapter.put(_s3_ref(), _CONTENT, _ORG)
        assert fresh_metrics.counter(STORAGE_UNAVAILABLE_TOTAL) == 1
        assert fresh_metrics.counter(STORAGE_UPLOAD_FAILED_TOTAL) == 0

    async def test_put_head_probe_403_counts_unavailable(
        self, adapter, fresh_metrics, mock_client
    ):
        # The idempotency head probe itself fails with 403 -> StorageUnavailable
        mock_client.head_object.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Denied"}}, "HeadObject"
        )
        with pytest.raises(StorageUnavailable):
            await adapter.put(_s3_ref(), _CONTENT, _ORG)
        assert fresh_metrics.counter(STORAGE_UNAVAILABLE_TOTAL) == 1
        assert fresh_metrics.counter(STORAGE_PUT_TOTAL) == 0


class TestAdapterGetMetrics:
    def _body(self):
        body = MagicMock()
        body.read.side_effect = [_CONTENT, b""]
        return body

    async def test_get_success_counts_get_and_latency(self, adapter, fresh_metrics, mock_client):
        mock_client.get_object.return_value = {"Body": self._body()}
        out = await adapter.get_to_temp(_s3_ref(), _ORG)
        try:
            assert out.read_bytes() == _CONTENT
        finally:
            os.unlink(out)
        assert fresh_metrics.counter(STORAGE_GET_TOTAL) == 1
        assert fresh_metrics.duration_stats(STORAGE_GET_LATENCY_SECONDS)["count"] == 1
        assert fresh_metrics.counter(STORAGE_READ_FAILURE_TOTAL) == 0

    async def test_get_checksum_mismatch_counts_read_failure_and_integrity(
        self, adapter, fresh_metrics, mock_client
    ):
        body = MagicMock()
        body.read.side_effect = [b"tampered content", b""]
        mock_client.get_object.return_value = {"Body": body}
        ref = StorageReference.from_s3(
            bucket=_BUCKET, key=_KEY, checksum_sha256="0" * 64, size_bytes=len(_CONTENT)
        )
        with pytest.raises(IntegrityError):
            await adapter.get_to_temp(ref, _ORG)
        snap = fresh_metrics.snapshot()["counters"]
        assert snap[STORAGE_READ_FAILURE_TOTAL] == 1
        assert snap[STORAGE_CHECKSUM_MISMATCH_TOTAL] == 1
        assert snap[STORAGE_INTEGRITY_ERROR_TOTAL] == 1
        assert fresh_metrics.duration_stats(STORAGE_READ_FAILURE_LATENCY_SECONDS)["count"] == 1
        assert fresh_metrics.counter(STORAGE_GET_TOTAL) == 0

    async def test_get_404_counts_read_failure_and_object_not_found(
        self, adapter, fresh_metrics, mock_client
    ):
        mock_client.get_object.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "Missing"}}, "GetObject"
        )
        with pytest.raises(ObjectNotFound):
            await adapter.get_to_temp(_s3_ref(), _ORG)
        snap = fresh_metrics.snapshot()["counters"]
        assert snap[STORAGE_READ_FAILURE_TOTAL] == 1
        assert snap[STORAGE_OBJECT_NOT_FOUND_TOTAL] == 1

    async def test_get_network_error_counts_read_failure_and_unavailable(
        self, adapter, fresh_metrics, mock_client
    ):
        mock_client.get_object.side_effect = botocore.exceptions.ReadTimeoutError(
            endpoint_url="http://127.0.0.1:9000"
        )
        with pytest.raises(StorageUnavailable):
            await adapter.get_to_temp(_s3_ref(), _ORG)
        snap = fresh_metrics.snapshot()["counters"]
        assert snap[STORAGE_READ_FAILURE_TOTAL] == 1
        assert snap[STORAGE_UNAVAILABLE_TOTAL] == 1


class TestAdapterExistsDeleteMetrics:
    async def test_exists_true_counts_nothing(self, adapter, fresh_metrics, mock_client):
        mock_client.head_object.return_value = {"ContentLength": 1}
        assert await adapter.exists(_s3_ref(), _ORG) is True
        moved = {n: v for n, v in fresh_metrics.snapshot()["counters"].items() if v != 0}
        assert moved == {}

    async def test_exists_404_false_counts_nothing(self, adapter, fresh_metrics, mock_client):
        # A genuine miss is normal semantics (False), NOT an error — no counter.
        mock_client.head_object.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject"
        )
        assert await adapter.exists(_s3_ref(), _ORG) is False
        moved = {n: v for n, v in fresh_metrics.snapshot()["counters"].items() if v != 0}
        assert moved == {}

    async def test_exists_403_counts_unavailable(self, adapter, fresh_metrics, mock_client):
        mock_client.head_object.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Denied"}}, "HeadObject"
        )
        with pytest.raises(StorageUnavailable):
            await adapter.exists(_s3_ref(), _ORG)
        assert fresh_metrics.counter(STORAGE_UNAVAILABLE_TOTAL) == 1

    async def test_delete_success_counts_nothing(self, adapter, fresh_metrics, mock_client):
        await adapter.delete(_s3_ref(), _ORG)
        moved = {n: v for n, v in fresh_metrics.snapshot()["counters"].items() if v != 0}
        assert moved == {}

    async def test_delete_404_counts_object_not_found(self, adapter, fresh_metrics, mock_client):
        mock_client.delete_object.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "Missing"}}, "DeleteObject"
        )
        with pytest.raises(ObjectNotFound):
            await adapter.delete(_s3_ref(), _ORG)
        assert fresh_metrics.counter(STORAGE_OBJECT_NOT_FOUND_TOTAL) == 1

    async def test_delete_client_error_counts_upload_failed_retryable(
        self, adapter, fresh_metrics, mock_client
    ):
        mock_client.delete_object.side_effect = botocore.exceptions.ClientError(
            {"Error": {"Code": "InternalError", "Message": "boom"}}, "DeleteObject"
        )
        with pytest.raises(UploadFailed) as ei:
            await adapter.delete(_s3_ref(), _ORG)
        assert ei.value.retryable is True
        assert fresh_metrics.counter(STORAGE_UPLOAD_FAILED_TOTAL) == 1


# ============================================================================
# 5. Startup probe metrics (D5)
# ============================================================================


class TestProbeMetrics:
    @staticmethod
    def _settings(**overrides):
        from backend.config import Settings

        base = dict(
            STORAGE_BACKEND="s3",
            STORAGE_S3_WRITES_ENABLED=False,
            STORAGE_LEGACY_READ_FALLBACK_ENABLED=True,
            STORAGE_S3_ENDPOINT="http://127.0.0.1:9000",
            STORAGE_S3_BUCKET=_BUCKET,
            STORAGE_S3_REGION="us-east-1",
            STORAGE_S3_ACCESS_KEY="x",
            STORAGE_S3_SECRET_KEY="y",
        )
        base.update(overrides)
        return Settings(**base)

    @pytest.fixture
    def probe_metrics(self, monkeypatch):
        m = StorageMetrics()
        monkeypatch.setattr(
            "backend.infrastructure.storage.service.storage_metrics", m
        )
        return m

    async def test_writes_off_is_strict_noop(self, probe_metrics):
        """Writes OFF ⇒ the probe does not run and NO probe metric is
        incremented (branch service.py:130-133 untouched)."""
        from backend.infrastructure.storage.service import probe_storage

        await probe_storage(self._settings(STORAGE_S3_WRITES_ENABLED=False))
        await probe_storage(
            self._settings(STORAGE_BACKEND="local", STORAGE_S3_WRITES_ENABLED=False)
        )
        assert probe_metrics.counter(STORAGE_PROBE_SUCCESS_TOTAL) == 0
        assert probe_metrics.counter(STORAGE_PROBE_FAILURE_TOTAL) == 0

    async def test_contradictory_config_counts_probe_failure(self, probe_metrics):
        from backend.infrastructure.storage.service import probe_storage

        with pytest.raises(RuntimeError):
            await probe_storage(
                self._settings(STORAGE_BACKEND="local", STORAGE_S3_WRITES_ENABLED=True)
            )
        assert probe_metrics.counter(STORAGE_PROBE_FAILURE_TOTAL) == 1
        assert probe_metrics.counter(STORAGE_PROBE_SUCCESS_TOTAL) == 0

    @staticmethod
    def _fake_adapter_factory(put_impl):
        class _FakeAdapter:
            """Fake S3 adapter for probe tests: remembers the put payload so
            the probe's round-trip content check passes."""

            def __init__(self, *args, **kwargs):
                self._payload = b""

            async def put(self, ref, payload, org_id, *, metadata=None):
                self._payload = payload
                return put_impl(ref, payload, org_id)

            async def get_to_temp(self, ref, org_id):
                fd, path = tempfile.mkstemp(prefix="realtoros-probe-test-")
                with os.fdopen(fd, "wb") as fh:
                    fh.write(self._payload)
                return Path(path)

            async def delete(self, ref, org_id):
                return None

        return _FakeAdapter

    async def test_probe_success_counts_success(self, probe_metrics, monkeypatch):
        from backend.application.storage.reference import StorageReference as SR
        from backend.infrastructure.storage.service import probe_storage

        def _put(ref, payload, org_id):
            return SR(
                provider="s3",
                bucket=_BUCKET,
                key=ref.key,
                checksum_sha256=ref.checksum_sha256,
                size_bytes=len(payload),
            )

        monkeypatch.setattr(
            "backend.infrastructure.storage.s3.S3StorageAdapter",
            self._fake_adapter_factory(_put),
        )
        await probe_storage(
            self._settings(STORAGE_S3_WRITES_ENABLED=True)
        )
        assert probe_metrics.counter(STORAGE_PROBE_SUCCESS_TOTAL) == 1
        assert probe_metrics.counter(STORAGE_PROBE_FAILURE_TOTAL) == 0

    async def test_probe_storage_error_counts_failure(self, probe_metrics, monkeypatch):
        from backend.infrastructure.storage.service import probe_storage

        def _put(ref, payload, org_id):
            raise StorageUnavailable("probe backend unreachable")

        monkeypatch.setattr(
            "backend.infrastructure.storage.s3.S3StorageAdapter",
            self._fake_adapter_factory(_put),
        )
        with pytest.raises(RuntimeError):
            await probe_storage(self._settings(STORAGE_S3_WRITES_ENABLED=True))
        assert probe_metrics.counter(STORAGE_PROBE_FAILURE_TOTAL) == 1
        assert probe_metrics.counter(STORAGE_PROBE_SUCCESS_TOTAL) == 0

    async def test_probe_unexpected_exception_counts_failure(self, probe_metrics, monkeypatch):
        from backend.infrastructure.storage.service import probe_storage

        def _put(ref, payload, org_id):
            raise ValueError("totally unexpected")

        monkeypatch.setattr(
            "backend.infrastructure.storage.s3.S3StorageAdapter",
            self._fake_adapter_factory(_put),
        )
        with pytest.raises(RuntimeError):
            await probe_storage(self._settings(STORAGE_S3_WRITES_ENABLED=True))
        assert probe_metrics.counter(STORAGE_PROBE_FAILURE_TOTAL) == 1
        assert probe_metrics.counter(STORAGE_PROBE_SUCCESS_TOTAL) == 0


# ============================================================================
# 6. /metrics wiring — exporter compatibility + main.py metric_sources
# ============================================================================


class TestMetricsWiring:
    def test_storage_metrics_is_exporter_compatible(self):
        """StorageMetrics satisfies the exporter's source protocol
        (snapshot + duration_samples) and exports the storage families."""
        from backend.infrastructure.automation.metrics_export import (
            PrometheusAutomationExporter,
        )

        m = StorageMetrics()
        exporter = PrometheusAutomationExporter(m)
        body = exporter.render()
        assert "storage_put_total" in body
        assert "storage_probe_failure_total" in body
        assert "storage_put_latency_seconds" in body
        # zero-valued pre-seeded families are visible — writes-OFF diagnostic
        assert "# TYPE storage_put_total counter" in body

    def test_main_metric_sources_includes_storage(self):
        """main.py wires the storage source into metric_sources (P1 §5/§6) —
        checked textually so no app startup is needed; the block between
        ``metric_sources = []`` and the exporter construction must append
        ``storage_metrics`` imported from the storage metrics module."""
        main_py = Path(__file__).resolve().parents[3] / "main.py"
        src = main_py.read_text(encoding="utf-8")
        assert "from backend.infrastructure.storage.metrics import storage_metrics" in src
        block = src[src.index("metric_sources = []") : src.index("PrometheusAutomationExporter(")]
        assert "metric_sources.append(storage_metrics)" in block

    def test_global_singleton_shared_across_modules(self):
        """The adapter default, the service probe and main.py all share the
        process-wide ``storage_metrics`` singleton (one source of truth)."""
        from backend.infrastructure.storage import service

        assert service.storage_metrics is storage_metrics
        # a default adapter (no metrics kwarg) uses the same singleton
        import boto3 as _boto3

        _orig = _boto3.client
        _boto3.client = MagicMock()  # type: ignore[assignment]
        try:
            adapter = S3StorageAdapter(_CFG)
        finally:
            _boto3.client = _orig
        assert adapter._metrics is storage_metrics
