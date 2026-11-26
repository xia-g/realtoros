"""Audit records data model matching canonical C09 physical contracts."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional, Dict, Any
from uuid import UUID, uuid4

VALID_ACTIONS = ("INSERT", "UPDATE", "DELETE")
VALID_ACTOR_TYPES = ("USER", "SERVICE", "WORKER")


@dataclass(frozen=True)
class AuditRecordEntry:
    """Represents a row in audit.audit_records partitioned by quarter."""
    audit_record_id: UUID = field(default_factory=uuid4)
    recorded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    tenant_id: UUID = field(default=None)
    table_schema: str = "app"
    table_name: str = ""
    record_id: UUID = field(default=None)
    action: str = "INSERT"  # strictly 'INSERT' | 'UPDATE' | 'DELETE'
    actor_type: str = "USER"  # 'USER' | 'SERVICE' | 'WORKER'
    actor_user_id: Optional[UUID] = None
    actor_service_id: Optional[str] = None
    client_ip: Optional[str] = None
    client_user_agent: Optional[str] = None
    statement_metadata: Dict[str, Any] = field(default_factory=dict)
    before_state: Optional[Dict[str, Any]] = None
    after_state: Optional[Dict[str, Any]] = None
    changed_fields: Optional[Dict[str, Any]] = None
    transaction_id: int = 0

    def validate_constraints(self) -> None:
        """Validate ck_audit_action_type and ck_audit_actor_attribution."""
        if self.action not in VALID_ACTIONS:
            raise ValueError(f"Invalid audit action: '{self.action}'. Must be one of {VALID_ACTIONS}")

        if self.actor_type not in VALID_ACTOR_TYPES:
            raise ValueError(f"Invalid actor_type: '{self.actor_type}'. Must be one of {VALID_ACTOR_TYPES}")

        # ck_audit_actor_attribution check
        if self.actor_type == "USER":
            if not self.actor_user_id or self.actor_service_id is not None:
                raise ValueError("USER actor in audit record requires actor_user_id and NULL actor_service_id")
        elif self.actor_type in ("SERVICE", "WORKER"):
            if self.actor_user_id is not None or not self.actor_service_id:
                raise ValueError(f"{self.actor_type} actor requires NULL actor_user_id and valid actor_service_id")

    @property
    def partition_name(self) -> str:
        """Calculate canonical quarterly partition name (C09 §4.2)."""
        year = self.recorded_at.year
        quarter = (self.recorded_at.month - 1) // 3 + 1
        return f"audit.audit_records_y{year}_q{quarter}"
