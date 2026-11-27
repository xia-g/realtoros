"""ConsumerStateRepository — canonical consumer dedup (app.consumer_dedup_log).

The canonical schema dropped the legacy ``consumer_processed_events`` table;
the durable dedup record is ``app.consumer_dedup_log`` (PK
``tenant_id, consumer_name, event_id``, forced RLS).

Every query therefore runs inside an explicit transaction with
``app.bind_session()`` so that ``app.require_tenant_id()`` — and the forced
RLS policies — resolve to the event's tenant. Without a tenant the table is
fail-closed (no rows visible, INSERT rejected), so callers that cannot derive
a tenant must skip dedup instead of calling here.
"""

from __future__ import annotations

from uuid import UUID

from structlog import get_logger

logger = get_logger(__name__)


class ConsumerStateRepository:
    """Repository for the canonical ``app.consumer_dedup_log`` table."""

    def __init__(self, dsn: str):
        self._dsn = dsn

    def _connect(self):
        import psycopg2
        return psycopg2.connect(self._dsn)

    @staticmethod
    def _bind(cur, tenant_id: UUID) -> None:
        cur.execute(
            "SELECT app.bind_session(%s, NULL, 'SERVICE', %s)",
            (str(tenant_id), "consumer-state-repository"),
        )

    def is_processed(self, consumer_name: str, event_id: UUID, tenant_id: UUID) -> bool:
        """Check if the event has already been processed by this consumer."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                self._bind(cur, tenant_id)
                cur.execute(
                    """
                    SELECT 1 FROM app.consumer_dedup_log
                    WHERE tenant_id = %s AND consumer_name = %s AND event_id = %s
                    """,
                    (str(tenant_id), consumer_name, str(event_id)),
                )
                return cur.fetchone() is not None
        finally:
            conn.close()

    def mark_processed(
        self,
        consumer_name: str,
        event_id: UUID,
        tenant_id: UUID,
        event_type: str,
    ) -> None:
        """Record that a consumer has processed an event."""
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                self._bind(cur, tenant_id)
                cur.execute(
                    """
                    INSERT INTO app.consumer_dedup_log
                        (tenant_id, consumer_name, event_id, event_type)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (tenant_id, consumer_name, event_id) DO NOTHING
                    """,
                    (str(tenant_id), consumer_name, str(event_id), event_type),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
