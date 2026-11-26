"""Transactional outbox data models and status vocabulary."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from uuid import UUID, uuid4


@dataclass(frozen=True)
class OutboxEvent:
    """Represents a row in outbox.outbox_events partitioned by occurred_at."""
    event_id: UUID = field(default_factory=uuid4)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    tenant_id: UUID = field(default=None)
    aggregate_type: str = ""
    aggregate_id: UUID = field(default=None)
    aggregate_seq: int = 1
    event_type: str = ""
    event_version: int = 1
    payload: Dict[str, Any] = field(default_factory=dict)
    status: str = "PENDING"  # 'PENDING' | 'CLAIMED' | 'PUBLISHED' | 'DEAD_LETTER'
    failed_attempts: int = 0
    next_attempt_at: Optional[datetime] = None

    @property
    def partition_name(self) -> str:
        """Monthly partition name per C08 §4."""
        return f"outbox.outbox_events_y{self.occurred_at.year}m{self.occurred_at.month:02d}"


@dataclass
class DeadLetterEvent:
    """Represents a poisoned event archived into outbox.dead_letter_events."""
    event_id: UUID
    tenant_id: UUID
    aggregate_type: str
    aggregate_id: UUID
    failed_attempts: int
    last_error: str
    archived_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
