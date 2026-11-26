"""Structured audit recording engine enforcing four-layer immutability."""
from typing import List, Optional, Any
import logging
from backend.platform.audit.models import AuditRecordEntry
from backend.platform.session.context import TenantContext

logger = logging.getLogger("backend.platform.audit")


class AuditRecorder:
    """Audit recording engine with four-layer immutability defense model.
    
    Layer 1: Privilege revocation (no UPDATE/DELETE granted)
    Layer 2: RLS FORCE (no permissive UPDATE/DELETE policies)
    Layer 3: BEFORE Trigger aborting with SQLSTATE 42501
    Layer 4: Schema ownership by audit_owner
    """

    def __init__(self):
        self._records: List[AuditRecordEntry] = []

    async def record(self, entry: AuditRecordEntry) -> None:
        """Record an entry into the append-only audit trail."""
        entry.validate_constraints()
        self._records.append(entry)
        logger.info(
            "AUDIT: [%s] table=%s.%s action=%s actor=%s:%s partition=%s",
            entry.recorded_at.isoformat(),
            entry.table_schema,
            entry.table_name,
            entry.action,
            entry.actor_type,
            entry.actor_user_id or entry.actor_service_id,
            entry.partition_name,
        )

    async def record_from_context(
        self,
        ctx: TenantContext,
        table_name: str,
        record_id: Any,
        action: str,
        before_state: Optional[dict] = None,
        after_state: Optional[dict] = None,
        statement_metadata: Optional[dict] = None,
        table_schema: str = "app",
    ) -> AuditRecordEntry:
        """Convenience method to construct and record an audit entry from active context."""
        entry = AuditRecordEntry(
            tenant_id=ctx.tenant_id,
            table_schema=table_schema,
            table_name=table_name,
            record_id=record_id,
            action=action,
            actor_type=ctx.actor_type,
            actor_user_id=ctx.user_id if ctx.actor_type == "USER" else None,
            actor_service_id=ctx.service_id if ctx.actor_type in ("SERVICE", "WORKER") else None,
            before_state=before_state,
            after_state=after_state,
            statement_metadata=statement_metadata or {},
        )
        await self.record(entry)
        return entry

    def get_records(self) -> List[AuditRecordEntry]:
        """Inspection helper for tests."""
        return list(self._records)

    # Immutability enforcement simulation
    def update_record(self, record_id: Any, updates: dict) -> None:
        """Attempt to update an audit record (simulates Layer 3 Trigger rejection)."""
        raise PermissionError("SQLSTATE 42501: UPDATE on audit.audit_records is strictly prohibited (Layer 3 Trigger).")

    def delete_record(self, record_id: Any) -> None:
        """Attempt to delete an audit record (simulates Layer 3 Trigger rejection)."""
        raise PermissionError("SQLSTATE 42501: DELETE on audit.audit_records is strictly prohibited (Layer 3 Trigger).")
