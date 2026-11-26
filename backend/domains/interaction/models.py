"""D04 Interaction domain: A-6 Relationship aggregate."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class Interaction(Entity):
    relationship_id: UUID = field(default=None)
    channel: str = "phone"  # 'phone' | 'email' | 'chat' | 'meeting'
    summary: str = ""
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class Relationship(AggregateRoot):
    """A-6 Relationship aggregate root (app.relationships)."""
    client_id: UUID = field(default=None)
    lead_source: str = "website"
    status: str = "active"
    interactions: List[Interaction] = field(default_factory=list)

    def log_interaction(self, channel: str, summary: str) -> Interaction:
        inter = Interaction(relationship_id=self.id, channel=channel, summary=summary)
        self.interactions.append(inter)
        self.increment_version()
        return inter


class RelationshipRepository(Repository[Relationship]):
    """Repository protocol for Relationship aggregate."""
    async def get_by_client_id(self, tenant_id: UUID, client_id: UUID) -> List[Relationship]: ...
