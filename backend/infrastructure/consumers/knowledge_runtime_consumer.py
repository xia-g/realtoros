"""KnowledgeRuntimeConsumer — consumes document.ready → semantic indexing.

Consumes document.ready events, orchestrates:
  1. Load document from DB
  2. Sync graph node (GraphLifecycleService)
  3. Embed chunks (EmbeddingPipeline)
  4. Search index update (minimal)

Key design points:
  - Extends BaseConsumer — inherits idempotent dedup via ConsumerStateRepository
  - Delegates ALL logic to KnowledgeRuntimeService
  - Consumer contains NO SQL, NO embedding generation, NO graph mutation
  - Two transaction boundaries: graph sync → embedding (separate sessions)
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import async_sessionmaker
from structlog import get_logger

from backend.core.integration_event import IntegrationEvent
from backend.infrastructure.consumer_base import (
    BaseConsumer,
)
from backend.services.knowledge_runtime.payload import (
    DocumentReadyPayload,
    resolve_organization_id,
)
from backend.services.knowledge_runtime.service import KnowledgeRuntimeService

logger = get_logger(__name__)


#: Producers allowed to originate ``document.ready``. The check is a defence in
#: depth: all events are written server-side, but metadata is a free-form dict, so
#: an unknown producer must not be able to drive a tenant-scoped read.
TRUSTED_DOCUMENT_READY_PRODUCERS = frozenset({"promote-to-deal", "document-lifecycle"})


class KnowledgeRuntimeConsumer(BaseConsumer):
    """Consumes document.ready → delegates to KnowledgeRuntimeService.

    Consumer is a thin orchestration layer. It does NOT contain:
      - SQL queries (load document, chunks)
      - Embedding generation
      - Graph mutations

    Everything is delegated to KnowledgeRuntimeService.
    """

    consumer_name = "knowledge_runtime"

    def __init__(
        self,
        dsn: str,
        session_factory: async_sessionmaker,
    ) -> None:
        super().__init__(consumer_name=self.consumer_name, dsn=dsn)
        self._service = KnowledgeRuntimeService(session_factory)

    async def _process(self, event: IntegrationEvent) -> None:
        """Process a document.ready event.

        Args:
            event: IntegrationEvent with payload containing
                   profile data. document_id comes from aggregate_id.
        """
        # event.payload may contain 'status', 'profile' etc.
        # DocumentReadyPayload expects: document_id, profile, source
        # Use aggregate_id as document_id (document UUID stored in outbox row)
        payload = DocumentReadyPayload(
            document_id=event.aggregate_id,
            profile=event.payload.get("profile", {}),
        )
        if event.event_type != "document.ready":
            logger.warning(
                "knowledge_runtime_unexpected_event_type",
                event_type=event.event_type,
                event_id=str(event.event_id),
            )
            return

        producer = str((event.metadata or {}).get("producer") or "").strip()
        if producer not in TRUSTED_DOCUMENT_READY_PRODUCERS:
            logger.error(
                "knowledge_runtime_untrusted_producer",
                producer=producer or "<missing>",
                document_id=str(event.aggregate_id),
                event_id=str(event.event_id),
            )
            return

        # Trusted precedence: contract field → producer metadata → producer payload
        # (document_lifecycle puts doc.organization_id straight from the DB row).
        organization_id = resolve_organization_id(payload, event.metadata) or str(
            event.payload.get("organization_id") or ""
        ).strip()
        payload = DocumentReadyPayload(
            document_id=payload.document_id,
            profile=payload.profile,
            source=payload.source,
            organization_id=organization_id or None,
        )

        logger.info(
            "knowledge_runtime_start",
            document_id=str(event.aggregate_id),
            correlation_id=(event.metadata or {}).get("correlation_id", ""),
        )

        await self._service.process(payload)
        logger.info(
            "knowledge_runtime_completed",
            document_id=str(event.aggregate_id),
            event_id=str(event.event_id),
            correlation_id=(event.metadata or {}).get("correlation_id", ""),
        )
