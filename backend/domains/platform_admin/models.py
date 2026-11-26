"""D20 Platform Admin domain: A-22 Metric and A-27 AuditRecord."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from uuid import UUID
from backend.domains.shared.models import AggregateRoot
from backend.domains.shared.repository import Repository


@dataclass
class Metric(AggregateRoot):
    """A-22 Metric aggregate root (app.metrics)."""
    metric_name: str = "deal_conversion_rate"
    metric_value: float = 0.0
    dimensions: Dict[str, str] = field(default_factory=dict)
    calculated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class AuditRecordAggregate(AggregateRoot):
    """A-27 AuditRecord aggregate root (audit.audit_records).
    
    Append-only and immutable. No version column in physical database per VC-1.
    """
    table_schema: str = "app"
    table_name: str = ""
    record_id: Optional[UUID] = None
    action: str = "INSERT"
    actor_type: str = "USER"
    actor_user_id: Optional[UUID] = None
    actor_service_id: Optional[str] = None
    statement_metadata: Dict[str, Any] = field(default_factory=dict)


class MetricRepository(Repository[Metric]): ...
class AuditRecordRepository(Repository[AuditRecordAggregate]): ...
