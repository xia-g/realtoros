"""knowledge-runtime tenant contract: producer → metadata → payload → consumer → projection.

DB-free. Verifies the trusted tenant chain and that every "no tenant" branch
fails closed without reading a document or enqueueing an event.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.services.knowledge_runtime.payload import (
    DocumentReadyPayload,
    resolve_organization_id,
)

ORG = "33333333-3333-3333-3333-333333333333"


# ── payload contract ──────────────────────────────────────────────────────


class TestPayloadContract:
    def test_organization_is_optional_for_old_events(self):
        payload = DocumentReadyPayload(document_id=uuid.uuid4())
        assert payload.organization_id is None
        assert payload.source == "document.ready"

    def test_organization_round_trips(self):
        payload = DocumentReadyPayload(document_id=uuid.uuid4(), organization_id=ORG)
        assert payload.organization_id == ORG

    def test_resolver_prefers_payload(self):
        payload = DocumentReadyPayload(document_id=uuid.uuid4(), organization_id=ORG)
        assert resolve_organization_id(payload, {"organization_id": "other"}) == ORG

    def test_resolver_falls_back_to_metadata(self):
        payload = DocumentReadyPayload(document_id=uuid.uuid4())
        assert resolve_organization_id(payload, {"organization_id": ORG}) == ORG

    def test_resolver_returns_empty_when_absent(self):
        payload = DocumentReadyPayload(document_id=uuid.uuid4())
        assert resolve_organization_id(payload, None) == ""
        assert resolve_organization_id(payload, {}) == ""
        assert resolve_organization_id(payload, {"organization_id": "   "}) == ""


# ── consumer → service ───────────────────────────────────────────────────


def _service():
    from backend.services.knowledge_runtime.service import KnowledgeRuntimeService

    def _never_called():  # pragma: no cover - asserted
        raise AssertionError("session factory must not be used without a tenant")

    return KnowledgeRuntimeService(_never_called)


class TestServiceFailClosed:
    def test_old_event_without_tenant_is_skipped(self):
        svc = _service()
        svc._load_document = AsyncMock()
        asyncio.run(svc.process(DocumentReadyPayload(document_id=uuid.uuid4())))
        svc._load_document.assert_not_called()

    def test_empty_tenant_is_skipped(self):
        svc = _service()
        svc._load_document = AsyncMock()
        asyncio.run(svc.process(DocumentReadyPayload(document_id=uuid.uuid4(), organization_id="  ")))
        svc._load_document.assert_not_called()

    def test_tenant_is_forwarded(self):
        svc = _service()
        svc._load_document = AsyncMock(return_value=None)

        class _Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        svc._session_factory = lambda: _Session()
        asyncio.run(svc.process(DocumentReadyPayload(document_id=uuid.uuid4(), organization_id=ORG)))
        svc._load_document.assert_awaited_once()
        assert svc._load_document.await_args.kwargs["organization_id"] == ORG


# ── consumer mapping (event → payload) ───────────────────────────────────


class TestConsumerMapping:
    def _run(self, metadata):
        from backend.infrastructure.consumers.knowledge_runtime_consumer import (
            KnowledgeRuntimeConsumer,
        )

        event = SimpleNamespace(
            aggregate_id=uuid.uuid4(),
            payload={},
            metadata=metadata,
            event_id=uuid.uuid4(),
            event_type="document.ready",
        )
        consumer = object.__new__(KnowledgeRuntimeConsumer)
        captured = {}

        class _Svc:
            async def process(self, payload):
                captured["payload"] = payload

        consumer._service = _Svc()
        asyncio.run(consumer._process(event))
        return captured["payload"]

    def test_metadata_tenant_reaches_payload(self):
        payload = self._run({"producer": "promote-to-deal", "organization_id": ORG})
        assert payload.organization_id == ORG

    def test_trusted_producer_without_tenant_leaves_payload_unscoped(self):
        payload = self._run({"producer": "promote-to-deal"})
        assert payload.organization_id is None

    def _run_expect_skip(self, metadata, event_type="document.ready"):
        from backend.infrastructure.consumers.knowledge_runtime_consumer import (
            KnowledgeRuntimeConsumer,
        )

        event = SimpleNamespace(
            aggregate_id=uuid.uuid4(),
            payload={"organization_id": ORG},
            metadata=metadata,
            event_id=uuid.uuid4(),
            event_type=event_type,
        )
        consumer = object.__new__(KnowledgeRuntimeConsumer)
        called = []

        class _Svc:
            async def process(self, payload):  # pragma: no cover - asserted
                called.append(payload)

        consumer._service = _Svc()
        asyncio.run(consumer._process(event))
        return called

    def test_unknown_producer_fails_closed(self):
        assert self._run_expect_skip({"producer": "evil", "organization_id": ORG}) == []

    def test_missing_producer_fails_closed(self):
        assert self._run_expect_skip({"organization_id": ORG}) == []
        assert self._run_expect_skip(None) == []

    def test_other_event_types_untouched(self):
        assert self._run_expect_skip({"producer": "promote-to-deal"}, event_type="deal.created") == []

    def test_producer_payload_tenant_is_honoured(self):
        """document_lifecycle emits organization_id in the event payload."""
        from backend.infrastructure.consumers.knowledge_runtime_consumer import (
            KnowledgeRuntimeConsumer,
        )

        event = SimpleNamespace(
            aggregate_id=uuid.uuid4(),
            payload={"organization_id": ORG, "profile": {}},
            metadata={"producer": "document-lifecycle"},
            event_id=uuid.uuid4(),
            event_type="document.ready",
        )
        consumer = object.__new__(KnowledgeRuntimeConsumer)
        captured = {}

        class _Svc:
            async def process(self, payload):
                captured["payload"] = payload

        consumer._service = _Svc()
        asyncio.run(consumer._process(event))
        assert captured["payload"].organization_id == ORG


# ── producer ─────────────────────────────────────────────────────────────


class TestProducer:
    def _emit(self, organization_id, monkeypatch):
        import backend.application.deal_application_service as das
        from backend.application.deal_application_service import DealApplicationService

        enqueued = []

        class _Outbox:
            def __init__(self, *a, **kw):
                pass

            def enqueue(self, event):
                enqueued.append(event)

        import backend.repositories.outbox_repository as obr

        monkeypatch.setattr(obr, "OutboxRepository", _Outbox)
        svc = object.__new__(DealApplicationService)
        svc._emit_document_ready(
            str(uuid.uuid4()), organization_id=organization_id, payload_updates={"profile": {}}
        )
        return enqueued

    def test_metadata_carries_trusted_tenant(self, monkeypatch):
        events = self._emit(ORG, monkeypatch)
        assert len(events) == 1
        event = events[0]
        assert event.metadata["organization_id"] == ORG
        assert event.metadata["producer"] == "promote-to-deal", "existing metadata preserved"
        assert event.payload["status"] == "READY"
        assert event.payload["profile"] == {}

    def test_missing_tenant_does_not_enqueue(self, monkeypatch):
        assert self._emit("", monkeypatch) == []
        assert self._emit(None, monkeypatch) == []


# ── projection regression ────────────────────────────────────────────────


class TestProjectionRegression:
    def test_projection_still_requires_organization(self):
        from pathlib import Path

        src = (
            Path(__file__).resolve().parents[4]
            / "backend/services/knowledge_runtime/document_projection_layer.py"
        ).read_text(encoding="utf-8")
        assert "p.organization_id = CAST(:organization_id AS text)" in src
        assert ":company_id IS NULL" not in src
        assert "MissingTenantContextError" in src
