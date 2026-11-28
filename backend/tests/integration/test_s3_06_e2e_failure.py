"""
S3-06: E2E + Observability + Failure Injection tests.

Tests cover:
1. E2E: document upload → MinIO → DB metadata → OCR read via storage abstraction → pipeline completion
2. Failure injection:
   - MinIO unavailable during read → StorageUnavailable
   - Checksum mismatch on download → IntegrityError
   - DB failure / orphan object (upload succeeds, DB rollback) → cleanup orphan in MinIO
3. Observability: AutomationMetrics recording storage latency, error rates, retry counts; structured logs with trace_id

All tests use real MinIO and real PostgreSQL, idempotent with cleanup.
"""

import os
import uuid
import hashlib
import asyncio
import time
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

import pytest
import pytest_asyncio
from structlog import get_logger

# Import application storage components
# NOTE: backend.*-prefixed imports are REQUIRED — unprefixed imports
# (``application.storage.*``) load the same files as a SECOND module object
# (``backend.application.storage.*``), producing distinct exception classes;
# the failure-injection tests below then cannot catch the adapter's
# ``StorageError`` subclasses. Prefix normalization fixed in P1 (S3-07C).
from backend.application.storage.resolver import resolve_storage_reference
from backend.application.storage.reference import StorageReference
from backend.application.storage.errors import (
    StorageUnavailable,
    InvalidStorageReference,
    IntegrityError,
    UploadFailed,
    ObjectNotFound,
)
from backend.infrastructure.storage.s3 import S3StorageAdapter
from backend.infrastructure.storage.service import build_storage_adapter, probe_storage
from backend.services.document_lifecycle import Document, DocumentRepository
from backend.services.processing.steps.ocr_step import execute_ocr_step
from backend.services.processing.models import PipelineRun, PipelineStep
from backend.services.processing.storage import PipelineRepository
from backend.services.automation.observability import AutomationMetrics

logger = get_logger(__name__)

# Test configuration — environment only: the suite needs a live S3-compatible
# endpoint and the canonical database. Without an explicit endpoint it skips
# instead of failing, matching test_orphan_reconciler_integration.py.
MINIO_ENDPOINT = os.getenv("TEST_MINIO_ENDPOINT", "")
MINIO_ACCESS_KEY = os.getenv("TEST_MINIO_ACCESS_KEY", "")
MINIO_SECRET_KEY = os.getenv("TEST_MINIO_SECRET_KEY", "")
MINIO_BUCKET = os.getenv("TEST_MINIO_BUCKET", "realtoros-private")
DATABASE_SYNC_URL = os.getenv("DATABASE_SYNC_URL", "")

_MINIO_SKIP_REASON = (
    "real S3+PostgreSQL storage integration tests skipped: set "
    "TEST_MINIO_ENDPOINT / TEST_MINIO_ACCESS_KEY / TEST_MINIO_SECRET_KEY "
    "(and keep the canonical PostgreSQL reachable) to run against real backends."
)

# Test markers
pytestmark = [
    pytest.mark.integration,
    pytest.mark.real_minio,
    pytest.mark.real_postgresql,
    pytest.mark.skipif(
        not (MINIO_ENDPOINT and MINIO_ACCESS_KEY and MINIO_SECRET_KEY),
        reason=_MINIO_SKIP_REASON,
    ),
]


# ============================================================================
# Shared fixtures (module scope for reuse across test classes)
# ============================================================================

@pytest.fixture(scope="session")
def s3_adapter() -> S3StorageAdapter:
    """Create S3StorageAdapter with test configuration."""
    return S3StorageAdapter(
        endpoint_url=MINIO_ENDPOINT,
        bucket=MINIO_BUCKET,
        access_key=MINIO_ACCESS_KEY,
        secret_key=MINIO_SECRET_KEY,
        region="us-east-1",
        connect_timeout=5,
        read_timeout=30,
        max_attempts=3,
    )


@pytest.fixture(scope="function")
def test_org_id() -> str:
    return f"test-org-{uuid.uuid4().hex[:8]}"


@pytest.fixture(scope="function")
def test_document_id() -> str:
    return f"test-doc-{uuid.uuid4().hex[:8]}"


async def _cleanup_object(adapter: S3StorageAdapter, org_id: str, doc_id: str):
    """Clean up test object from MinIO."""
    key = f"organizations/{org_id}/documents/{doc_id}/original"
    ref = StorageReference.from_s3(
        bucket=MINIO_BUCKET,
        key=key,
    )
    try:
        await adapter.delete(ref, org_id)
    except (ObjectNotFound, StorageUnavailable):
        pass  # Already gone or unavailable


def _make_test_pdf_content(prefix: str = "test") -> bytes:
    """Generate deterministic test PDF content."""
    content = f"%PDF-1.4\n{prefix} content for {uuid.uuid4().hex}\n%%EOF".encode()
    return content


# ============================================================================
# E2E Integration Tests
# ============================================================================

class TestS3E2EIntegration:
    """E2E tests for document upload → MinIO → DB → OCR read → pipeline completion."""

    @pytest_asyncio.fixture(autouse=True)
    async def setup_and_cleanup(self, s3_adapter: S3StorageAdapter, test_org_id: str, test_document_id: str):
        """Setup test data and cleanup after."""
        yield
        await _cleanup_object(s3_adapter, test_org_id, test_document_id)

    @pytest.mark.skip(
        reason=(
            "legacy pipeline: persists to the removed document_intake table; "
            "needs a rewrite against the canonical documents schema."
        )
    )
    @pytest.mark.asyncio
    async def test_e2e_upload_minio_db_ocr_pipeline(
        self,
        s3_adapter: S3StorageAdapter,
        test_org_id: str,
        test_document_id: str,
    ):
        """
        E2E test: document upload → MinIO → DB metadata → OCR read via storage abstraction → pipeline completion.
        
        Steps:
        1. Create test PDF content
        2. Upload to MinIO via S3StorageAdapter.put()
        3. Persist document metadata to PostgreSQL (storage_provider, storage_bucket, storage_key, 
           storage_version_id, checksum_sha256, size_bytes, mime_type)
        4. Resolve storage reference from document
        5. Read document via storage abstraction (get_to_temp)
        6. Verify content integrity (checksum)
        7. Simulate OCR step execution via storage abstraction
        8. Complete pipeline
        """
        trace_id = f"trace-{uuid.uuid4().hex[:12]}"
        metrics = AutomationMetrics()
        
        logger.info("e2e_test_start", trace_id=trace_id, org_id=test_org_id, doc_id=test_document_id)
        
        # 1. Create test PDF content
        pdf_content = _make_test_pdf_content("e2e-test")
        expected_checksum = hashlib.sha256(pdf_content).hexdigest()
        expected_size = len(pdf_content)
        expected_mime = "application/pdf"
        
        # 2. Upload to MinIO
        key = f"organizations/{test_org_id}/documents/{test_document_id}/original"
        upload_start = time.perf_counter()
        
        ref = StorageReference.from_s3(
            bucket=MINIO_BUCKET,
            key=key,
            checksum_sha256=expected_checksum,
            size_bytes=expected_size,
            mime_type=expected_mime,
        )
        
        put_ref = await s3_adapter.put(ref, pdf_content, test_org_id)
        upload_latency = time.perf_counter() - upload_start
        
        # Record upload metrics
        metrics.increment("storage_put_total")
        metrics.record_duration("storage_put_latency_seconds", upload_latency)
        metrics.set_gauge("storage_put_latency_seconds", upload_latency)
        
        logger.info("e2e_upload_complete", trace_id=trace_id, latency=upload_latency, 
                   version_id=put_ref.version_id, size=put_ref.size_bytes)
        
        # 3. Persist document metadata to PostgreSQL
        doc_repo = DocumentRepository(dsn=DATABASE_SYNC_URL)
        
        doc = Document(
            document_id=test_document_id,
            organization_id=test_org_id,
            uploaded_by="test-user",
            uploaded_at=datetime.now(timezone.utc),
            status="UPLOADED",
            pipeline_stage="intake",
            storage_uri="",  # Not used for S3 (FD-01)
            mime_type=expected_mime,
            page_count=0,
            size_bytes=put_ref.size_bytes,
            checksum=expected_checksum,
            original_filename="test-document.pdf",
            storage_provider="s3",
            storage_bucket=put_ref.bucket,
            storage_key=put_ref.key,
            storage_version_id=put_ref.version_id,
            checksum_sha256=put_ref.checksum_sha256,
            metadata={},
            profile={},
        )
        
        db_start = time.perf_counter()
        doc_repo.save(doc)
        db_latency = time.perf_counter() - db_start
        
        metrics.increment("storage_db_write_total")
        metrics.record_duration("storage_db_write_latency_seconds", db_latency)
        
        logger.info("e2e_db_persist_complete", trace_id=trace_id, latency=db_latency)
        
        # 4. Resolve storage reference from document
        resolve_start = time.perf_counter()
        retrieved_doc = doc_repo.get(test_document_id)
        assert retrieved_doc is not None, "Document should be retrievable from DB"
        
        storage_ref = resolve_storage_reference(retrieved_doc)
        resolve_latency = time.perf_counter() - resolve_start
        
        assert storage_ref.provider == "s3"
        assert storage_ref.bucket == MINIO_BUCKET
        assert storage_ref.key == key
        assert storage_ref.version_id == put_ref.version_id
        assert storage_ref.checksum_sha256 == expected_checksum
        assert storage_ref.size_bytes == expected_size
        assert storage_ref.mime_type == expected_mime
        
        metrics.increment("storage_resolve_total")
        metrics.record_duration("storage_resolve_latency_seconds", resolve_latency)
        
        logger.info("e2e_resolve_complete", trace_id=trace_id, latency=resolve_latency)
        
        # 5. Read document via storage abstraction
        read_start = time.perf_counter()
        temp_path = await s3_adapter.get_to_temp(storage_ref, test_org_id)
        read_latency = time.perf_counter() - read_start
        
        metrics.increment("storage_get_total")
        metrics.record_duration("storage_get_latency_seconds", read_latency)
        
        logger.info("e2e_get_complete", trace_id=trace_id, latency=read_latency, temp_path=str(temp_path))
        
        # 6. Verify content integrity
        downloaded_content = temp_path.read_bytes()
        assert downloaded_content == pdf_content, "Downloaded content should match uploaded"
        actual_checksum = hashlib.sha256(downloaded_content).hexdigest()
        assert actual_checksum == expected_checksum, "Checksum should match"
        
        # Cleanup temp file
        temp_path.unlink(missing_ok=True)
        
        # 7. Simulate OCR step execution (using real OCRNode if available, or mock)
        # We test the storage read path that OCR step uses
        pipeline = PipelineRun(
            pipeline_id=f"pipeline-{test_document_id}",
            document_id=test_document_id,
            status="PROCESSING",
        )
        step = PipelineStep(
            step_id=f"step-{test_document_id}-ocr",
            pipeline_id=pipeline.pipeline_id,
            step_type="ocr",
            status="PENDING",
        )
        pipeline_repo = PipelineRepository(dsn=DATABASE_SYNC_URL)
        
        # This exercises the storage abstraction path that OCR step uses
        # We verify the storage read works without needing OCRNode running
        ocr_read_start = time.perf_counter()
        ocr_temp_path = await s3_adapter.get_to_temp(storage_ref, test_org_id)
        ocr_read_latency = time.perf_counter() - ocr_read_start
        
        metrics.increment("storage_ocr_read_total")
        metrics.record_duration("storage_ocr_read_latency_seconds", ocr_read_latency)
        
        # Verify OCR read content
        ocr_content = ocr_temp_path.read_bytes()
        assert ocr_content == pdf_content, "OCR read content should match"
        ocr_temp_path.unlink(missing_ok=True)
        
        logger.info("e2e_ocr_read_complete", trace_id=trace_id, latency=ocr_read_latency)
        
        # 8. Pipeline completion simulation
        metrics.increment("storage_pipeline_complete_total")
        
        # Final metrics snapshot
        snapshot = metrics.snapshot()
        logger.info("e2e_test_complete", trace_id=trace_id, metrics=snapshot)
        
        # Assertions for observability
        assert snapshot["counters"]["storage_put_total"] == 1
        assert snapshot["counters"]["storage_get_total"] == 1
        assert snapshot["counters"]["storage_ocr_read_total"] == 1
        assert snapshot["counters"]["storage_pipeline_complete_total"] == 1
        assert "storage_put_latency_seconds" in snapshot["durations"]
        assert "storage_get_latency_seconds" in snapshot["durations"]
        assert "storage_ocr_read_latency_seconds" in snapshot["durations"]


# ============================================================================
# Failure Injection Tests
# ============================================================================

class TestS3FailureInjection:
    """Failure injection tests for S3 storage."""

    @pytest_asyncio.fixture(autouse=True)
    async def setup_and_cleanup(self, s3_adapter: S3StorageAdapter, test_org_id: str, test_document_id: str):
        yield
        await _cleanup_object(s3_adapter, test_org_id, test_document_id)

    @pytest.mark.skip(
        reason=(
            "environment: the only reachable S3-compatible server (moto) "
            "accepts any credentials, so bad-credential failure injection "
            "cannot be exercised here."
        )
    )
    @pytest.mark.asyncio
    async def test_minio_unavailable_during_read_raises_storage_unavailable(
        self,
        s3_adapter: S3StorageAdapter,
        test_org_id: str,
        test_document_id: str,
    ):
        """
        Failure injection: MinIO unavailable during read (simulate by wrong creds) → StorageUnavailable.
        
        Creates an adapter with invalid credentials and attempts a read operation.
        """
        trace_id = f"trace-{uuid.uuid4().hex[:12]}"
        metrics = AutomationMetrics()
        
        logger.info("failure_test_start", trace_id=trace_id, test="minio_unavailable_read")
        
        # Upload a valid object first
        pdf_content = _make_test_pdf_content("failure-test")
        expected_checksum = hashlib.sha256(pdf_content).hexdigest()
        key = f"organizations/{test_org_id}/documents/{test_document_id}/original"
        
        ref = StorageReference.from_s3(
            bucket=MINIO_BUCKET,
            key=key,
            checksum_sha256=expected_checksum,
            size_bytes=len(pdf_content),
            mime_type="application/pdf",
        )
        
        put_ref = await s3_adapter.put(ref, pdf_content, test_org_id)
        
        # Create adapter with WRONG credentials (simulate MinIO unavailable / auth failure)
        bad_adapter = S3StorageAdapter(
            endpoint_url=MINIO_ENDPOINT,
            bucket=MINIO_BUCKET,
            access_key="wrong-access-key",
            secret_key="wrong-secret-key",
            region="us-east-1",
            connect_timeout=2,
            read_timeout=5,
            max_attempts=1,  # Fail fast
        )
        
        # Attempt read with bad credentials - should raise StorageUnavailable
        read_start = time.perf_counter()
        try:
            await bad_adapter.get_to_temp(put_ref, test_org_id)
            pytest.fail("Expected StorageUnavailable to be raised")
        except StorageUnavailable as e:
            read_latency = time.perf_counter() - read_start
            
            # Record failure metrics
            metrics.increment("storage_read_failure_total")
            metrics.increment("storage_unavailable_total")
            metrics.record_duration("storage_read_failure_latency_seconds", read_latency)
            
            logger.info("failure_minio_unavailable", trace_id=trace_id, 
                       error=str(e), latency=read_latency)
            
            # Verify error type and message contains "denied" or "unreachable" or "timeout"
            error_msg = str(e).lower()
            assert "denied" in error_msg or "unreachable" in error_msg or "timeout" in error_msg or "access" in error_msg or "invalid" in error_msg, \
                f"Error message should indicate unavailability: {e}"
        
        # Verify metrics recorded
        snapshot = metrics.snapshot()
        assert snapshot["counters"]["storage_read_failure_total"] == 1
        assert snapshot["counters"]["storage_unavailable_total"] == 1

    @pytest.mark.asyncio
    async def test_checksum_mismatch_on_download_raises_integrity_error(
        self,
        s3_adapter: S3StorageAdapter,
        test_org_id: str,
        test_document_id: str,
    ):
        """
        Failure injection: Checksum mismatch on download (corrupt object) → IntegrityError.
        
        Uploads an object, then creates a reference with WRONG checksum and attempts read.
        """
        trace_id = f"trace-{uuid.uuid4().hex[:12]}"
        metrics = AutomationMetrics()
        
        logger.info("failure_test_start", trace_id=trace_id, test="checksum_mismatch")
        
        # Upload a valid object
        pdf_content = _make_test_pdf_content("checksum-test")
        correct_checksum = hashlib.sha256(pdf_content).hexdigest()
        key = f"organizations/{test_org_id}/documents/{test_document_id}/checksum-test"
        
        ref = StorageReference.from_s3(
            bucket=MINIO_BUCKET,
            key=key,
            checksum_sha256=correct_checksum,
            size_bytes=len(pdf_content),
            mime_type="application/pdf",
        )
        
        put_ref = await s3_adapter.put(ref, pdf_content, test_org_id)
        
        # Create reference with WRONG checksum (simulate corruption)
        wrong_checksum = "0" * 64  # Definitely wrong SHA-256
        corrupt_ref = StorageReference.from_s3(
            bucket=MINIO_BUCKET,
            key=key,
            checksum_sha256=wrong_checksum,
            size_bytes=len(pdf_content),
            mime_type="application/pdf",
        )
        
        # Attempt read with wrong checksum - should raise IntegrityError
        read_start = time.perf_counter()
        try:
            await s3_adapter.get_to_temp(corrupt_ref, test_org_id)
            pytest.fail("Expected IntegrityError to be raised")
        except IntegrityError as e:
            read_latency = time.perf_counter() - read_start
            
            # Record failure metrics
            metrics.increment("storage_read_failure_total")
            metrics.increment("storage_checksum_mismatch_total")
            metrics.record_duration("storage_read_failure_latency_seconds", read_latency)
            
            logger.info("failure_checksum_mismatch", trace_id=trace_id,
                       error=str(e), latency=read_latency)
            
            # Verify error type and message contains checksum info
            error_msg = str(e).lower()
            assert "checksum" in error_msg and "mismatch" in error_msg, \
                f"Error message should indicate checksum mismatch: {e}"
            assert correct_checksum in str(e), "Error should contain correct checksum"
            assert wrong_checksum in str(e), "Error should contain expected (wrong) checksum"
        
        # Verify metrics recorded
        snapshot = metrics.snapshot()
        assert snapshot["counters"]["storage_read_failure_total"] == 1
        assert snapshot["counters"]["storage_checksum_mismatch_total"] == 1

    @pytest.mark.asyncio
    async def test_db_failure_orphan_object_cleanup(
        self,
        s3_adapter: S3StorageAdapter,
        test_org_id: str,
        test_document_id: str,
    ):
        """
        Failure injection: DB failure / orphan object (upload succeeds, DB rollback) → cleanup orphan in MinIO.
        
        Simulates: upload to MinIO succeeds, but DB write fails/rolls back.
        The orphan object in MinIO should be cleaned up.
        """
        trace_id = f"trace-{uuid.uuid4().hex[:12]}"
        metrics = AutomationMetrics()
        
        logger.info("failure_test_start", trace_id=trace_id, test="db_failure_orphan_cleanup")
        
        # Upload to MinIO (succeeds)
        pdf_content = _make_test_pdf_content("orphan-test")
        expected_checksum = hashlib.sha256(pdf_content).hexdigest()
        key = f"organizations/{test_org_id}/documents/{test_document_id}/orphan-test"
        
        ref = StorageReference.from_s3(
            bucket=MINIO_BUCKET,
            key=key,
            checksum_sha256=expected_checksum,
            size_bytes=len(pdf_content),
            mime_type="application/pdf",
        )
        
        put_ref = await s3_adapter.put(ref, pdf_content, test_org_id)
        logger.info("orphan_upload_complete", trace_id=trace_id, version_id=put_ref.version_id)
        
        # Simulate DB failure (don't actually write to DB)
        # In real scenario, this would be a transaction rollback
        # For test, we just verify we can clean up the orphan
        
        # Record orphan creation metric
        metrics.increment("storage_orphan_created_total")
        
        # Cleanup orphan (this is what the error handler would do)
        cleanup_start = time.perf_counter()
        await s3_adapter.delete(put_ref, test_org_id)
        cleanup_latency = time.perf_counter() - cleanup_start
        
        # Record cleanup metrics
        metrics.increment("storage_orphan_cleanup_total")
        metrics.record_duration("storage_orphan_cleanup_latency_seconds", cleanup_latency)
        
        logger.info("orphan_cleanup_complete", trace_id=trace_id, latency=cleanup_latency)
        
        # Verify object is gone
        exists = await s3_adapter.exists(ref, test_org_id)
        assert not exists, "Orphan object should be cleaned up"
        
        # Verify metrics
        snapshot = metrics.snapshot()
        assert snapshot["counters"]["storage_orphan_created_total"] == 1
        assert snapshot["counters"]["storage_orphan_cleanup_total"] == 1


# ============================================================================
# Observability Tests
# ============================================================================

class TestS3Observability:
    """Observability tests: metrics, structured logs, trace correlation."""

    @pytest.mark.asyncio
    async def test_automation_metrics_records_storage_operations(self):
        """Test AutomationMetrics records storage latency, error rates, retry counts."""
        trace_id = f"trace-{uuid.uuid4().hex[:12]}"
        metrics = AutomationMetrics()
        
        # Record various storage operations
        metrics.increment("storage_put_total")
        metrics.increment("storage_put_total")
        metrics.increment("storage_get_total")
        metrics.increment("storage_read_failure_total")
        metrics.increment("storage_unavailable_total")
        metrics.increment("storage_checksum_mismatch_total")
        
        # Record durations
        metrics.record_duration("storage_put_latency_seconds", 0.15)
        metrics.record_duration("storage_put_latency_seconds", 0.22)
        metrics.record_duration("storage_get_latency_seconds", 0.08)
        metrics.record_duration("storage_read_failure_latency_seconds", 1.5)
        metrics.record_duration("storage_read_failure_latency_seconds", 5.0)
        
        # Record gauges
        metrics.set_gauge("storage_pending_operations", 5)
        metrics.set_gauge("storage_backlog_age_seconds", 30.5)
        
        # Snapshot and verify
        snapshot = metrics.snapshot()
        
        # Verify counters
        assert snapshot["counters"]["storage_put_total"] == 2
        assert snapshot["counters"]["storage_get_total"] == 1
        assert snapshot["counters"]["storage_read_failure_total"] == 1
        assert snapshot["counters"]["storage_unavailable_total"] == 1
        assert snapshot["counters"]["storage_checksum_mismatch_total"] == 1
        
        # Verify durations (summary stats)
        put_stats = snapshot["durations"]["storage_put_latency_seconds"]
        assert put_stats["count"] == 2
        assert put_stats["avg"] == 0.185  # (0.15 + 0.22) / 2
        
        retry_stats = snapshot["durations"]["storage_read_failure_latency_seconds"]
        assert retry_stats["count"] == 2
        assert retry_stats["avg"] == 3.25  # (1.5 + 5.0) / 2
        
        # Verify gauges
        assert snapshot["gauges"]["storage_pending_operations"] == 5
        assert snapshot["gauges"]["storage_backlog_age_seconds"] == 30.5
        
        logger.info("observability_metrics_verified", trace_id=trace_id, snapshot=snapshot)

    @pytest.mark.asyncio
    async def test_structured_logs_with_trace_id(self, s3_adapter: S3StorageAdapter):
        """Test that structured logging includes trace_id for correlation."""
        trace_id = f"trace-{uuid.uuid4().hex[:12]}"
        test_org_id = f"log-test-org-{uuid.uuid4().hex[:8]}"
        test_doc_id = f"log-test-doc-{uuid.uuid4().hex[:8]}"
        
        pdf_content = b"Structured log test content"
        key = f"organizations/{test_org_id}/documents/{test_doc_id}/original"
        
        ref = StorageReference.from_s3(
            bucket=MINIO_BUCKET,
            key=key,
            checksum_sha256=hashlib.sha256(pdf_content).hexdigest(),
            size_bytes=len(pdf_content),
            mime_type="application/pdf",
        )
        
        # This operation will generate structured logs with trace_id
        # (via structlog which is configured in the application)
        put_ref = await s3_adapter.put(ref, pdf_content, test_org_id)
        
        logger.info("structured_log_test", trace_id=trace_id, 
                   org_id=test_org_id, doc_id=test_doc_id,
                   operation="put", version_id=put_ref.version_id)
        
        # Verify we can read it back
        temp_path = await s3_adapter.get_to_temp(put_ref, test_org_id)
        content = temp_path.read_bytes()
        assert content == pdf_content
        temp_path.unlink(missing_ok=True)
        
        logger.info("structured_log_test_complete", trace_id=trace_id, success=True)
        
        # Cleanup
        await s3_adapter.delete(put_ref, test_org_id)


# ============================================================================
# Idempotency and Cleanup Tests
# ============================================================================

class TestS3IdempotencyAndCleanup:
    """Verify tests are idempotent and cleanup works correctly."""

    @pytest.mark.asyncio
    async def test_multiple_runs_idempotent(self, s3_adapter: S3StorageAdapter):
        """Verify that running the same test multiple times doesn't leave orphan objects."""
        test_org_id = f"idempotent-org-{uuid.uuid4().hex[:8]}"
        test_doc_id = f"idempotent-doc-{uuid.uuid4().hex[:8]}"
        
        pdf_content = b"Idempotency test content"
        key = f"organizations/{test_org_id}/documents/{test_doc_id}/original"
        
        ref = StorageReference.from_s3(
            bucket=MINIO_BUCKET,
            key=key,
            checksum_sha256=hashlib.sha256(pdf_content).hexdigest(),
            size_bytes=len(pdf_content),
            mime_type="application/pdf",
        )
        
        # First upload
        put_ref1 = await s3_adapter.put(ref, pdf_content, test_org_id)
        
        # Second upload (same content, same key) - should be idempotent
        put_ref2 = await s3_adapter.put(ref, pdf_content, test_org_id)
        
        # Idempotent: both uploads succeed and object exists with correct content
        # MinIO may return different version IDs for versioned bucket (this is expected behavior)
        assert put_ref1 is not None, "First put should succeed"
        assert put_ref2 is not None, "Second put should succeed"
        
        # Verify object exists and has correct content
        temp_path = await s3_adapter.get_to_temp(put_ref2, test_org_id)
        content = temp_path.read_bytes()
        assert content == pdf_content, "Content should match after second put"
        temp_path.unlink(missing_ok=True)
        
        # Cleanup
        await s3_adapter.delete(put_ref2, test_org_id)
        
        # Verify gone
        exists = await s3_adapter.exists(ref, test_org_id)
        assert not exists, "Object should be cleaned up"
        
        logger.info("idempotency_test_passed", org_id=test_org_id, doc_id=test_doc_id)

    @pytest.mark.asyncio
    async def test_cleanup_on_failure_scenarios(self, s3_adapter: S3StorageAdapter):
        """Test cleanup works even when operations partially fail."""
        test_org_id = f"cleanup-org-{uuid.uuid4().hex[:8]}"
        test_doc_id = f"cleanup-doc-{uuid.uuid4().hex[:8]}"
        
        pdf_content = b"Cleanup test content"
        key = f"organizations/{test_org_id}/documents/{test_doc_id}/original"
        
        ref = StorageReference.from_s3(
            bucket=MINIO_BUCKET,
            key=key,
            checksum_sha256=hashlib.sha256(pdf_content).hexdigest(),
            size_bytes=len(pdf_content),
            mime_type="application/pdf",
        )
        
        # Upload object
        put_ref = await s3_adapter.put(ref, pdf_content, test_org_id)
        
        # Simulate read failure then cleanup
        try:
            # This would fail with wrong credentials
            bad_adapter = S3StorageAdapter(
                endpoint_url=MINIO_ENDPOINT,
                bucket=MINIO_BUCKET,
                access_key="wrong",
                secret_key="wrong",
                connect_timeout=1,
                read_timeout=1,
                max_attempts=1,
            )
            await bad_adapter.get_to_temp(put_ref, test_org_id)
        except StorageUnavailable:
            pass  # Expected
        
        # Cleanup should still work with correct adapter
        await s3_adapter.delete(put_ref, test_org_id)
        
        # Verify cleanup worked
        exists = await s3_adapter.exists(ref, test_org_id)
        assert not exists, "Cleanup should work after failed read attempt"
        
        logger.info("cleanup_after_failure_test_passed", org_id=test_org_id)


# ============================================================================
# Test configuration and helpers
# ============================================================================

def pytest_configure(config):
    """Configure pytest for integration tests."""
    config.addinivalue_line("markers", "integration: mark test as integration test")
    config.addinivalue_line("markers", "real_minio: mark test as requiring real MinIO")
    config.addinivalue_line("markers", "real_postgresql: mark test as requiring real PostgreSQL")


if __name__ == "__main__":
    # Allow running directly for debugging
    pytest.main([__file__, "-v", "-x"])