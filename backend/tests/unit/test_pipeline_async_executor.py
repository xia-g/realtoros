"""Regression tests: PipelineOrchestrator.run_pipeline executor contract.

Covers the RUNTIME/INTEGRATION bug where run_pipeline called async step
executors (e.g. ``execute_ocr_step``) without ``await``, producing
``RuntimeWarning: coroutine ... was never awaited`` and always-FAILED
pipelines.

Canonical contract (mixed):
  - async executors (OCR)  -> awaited via ``inspect.iscoroutinefunction``
  - sync executors (classification/extraction/knowledge) -> direct call

Pure unit tests: no database, fake repository.
"""
from __future__ import annotations

import pytest

from backend.services.processing.models import PipelineRun, PipelineStep
from backend.services.processing.pipeline import PipelineOrchestrator


class _FakePipelineRepository:
    """In-memory PipelineRepository double (sync, no-op persistence)."""

    def __init__(self, pipeline: PipelineRun, steps: list[PipelineStep]):
        self._pipeline = pipeline
        self._steps = steps

    def get_pipeline(self, pipeline_id: str) -> PipelineRun | None:
        return self._pipeline

    def get_steps(self, pipeline_id: str) -> list[PipelineStep]:
        return self._steps

    def save_pipeline(self, pipeline: PipelineRun) -> None:
        self._pipeline = pipeline

    def save_step(self, step: PipelineStep) -> None:
        pass

    def update_step_status(self, step_id: str, status: str, error: str = "",
                           result: dict | None = None) -> None:
        for s in self._steps:
            if s.step_id == step_id:
                s.status = status
                s.error = error
                if result is not None:
                    s.result = result


def _make_orch(step_type: str) -> tuple[PipelineOrchestrator, PipelineRun, PipelineStep]:
    pipeline = PipelineRun(pipeline_id="pipe-1", document_id="doc-1", status="PENDING")
    step = PipelineStep(step_id="step-1", pipeline_id="pipe-1", step_type=step_type,
                        status="PENDING", order_index=0)
    orch = PipelineOrchestrator(dsn="sqlite:///:memory:")
    orch._repo = _FakePipelineRepository(pipeline, [step])
    return orch, pipeline, step


class TestPipelineExecutorContract:

    @pytest.mark.asyncio
    async def test_async_executor_is_awaited(self):
        """Async step executor (OCR contract) must be awaited -> COMPLETED."""
        orch, pipeline, step = _make_orch("ocr")

        async def fake_ocr(pipeline, step, repo):
            return True, {"ok": True, "confidence": 0.95}

        result = await orch.run_pipeline("pipe-1", {"ocr": fake_ocr})

        assert result.status == "COMPLETED"
        assert step.status == "COMPLETED"
        assert step.result == {"ok": True, "confidence": 0.95}
        assert result.completed_at is not None

    @pytest.mark.asyncio
    async def test_sync_executor_still_works(self):
        """Sync step executor (classification/extraction/knowledge) direct call."""
        orch, pipeline, step = _make_orch("classification")

        def fake_classify(pipeline, step, repo):
            return True, {"document_type": "contract", "confidence": 0.9}

        result = await orch.run_pipeline("pipe-1", {"classification": fake_classify})

        assert result.status == "COMPLETED"
        assert step.status == "COMPLETED"
        assert step.result == {"document_type": "contract", "confidence": 0.9}

    @pytest.mark.asyncio
    async def test_mixed_async_and_sync_executors(self):
        """Production shape: async OCR + sync classification in one run."""
        pipeline = PipelineRun(pipeline_id="pipe-1", document_id="doc-1", status="PENDING")
        ocr_step = PipelineStep(step_id="step-ocr", pipeline_id="pipe-1", step_type="ocr",
                                status="PENDING", order_index=0)
        cls_step = PipelineStep(step_id="step-cls", pipeline_id="pipe-1", step_type="classification",
                                status="PENDING", order_index=1)
        orch = PipelineOrchestrator(dsn="sqlite:///:memory:")
        orch._repo = _FakePipelineRepository(pipeline, [ocr_step, cls_step])

        async def fake_ocr(pipeline, step, repo):
            return True, {"ok": True}

        def fake_classify(pipeline, step, repo):
            return True, {"document_type": "contract"}

        result = await orch.run_pipeline(
            "pipe-1",
            {"ocr": fake_ocr, "classification": fake_classify},
        )

        assert result.status == "COMPLETED"
        assert ocr_step.status == "COMPLETED"
        assert cls_step.status == "COMPLETED"
        assert ocr_step.result == {"ok": True}
        assert cls_step.result == {"document_type": "contract"}

    @pytest.mark.asyncio
    async def test_failed_async_executor_marks_pipeline_failed(self):
        """Failed async executor must mark step + pipeline FAILED (error path)."""
        orch, pipeline, step = _make_orch("ocr")

        async def failing_ocr(pipeline, step, repo):
            return False, "OCR node unreachable"

        result = await orch.run_pipeline("pipe-1", {"ocr": failing_ocr})

        assert result.status == "FAILED"
        assert step.status == "FAILED"
        assert step.error == "OCR node unreachable"
