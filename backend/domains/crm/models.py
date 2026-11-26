"""D03 CRM domain: A-4 Client and A-5 Counterparty aggregates."""
from dataclasses import dataclass, field
from typing import List, Optional
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class ClientPreference(Entity):
    client_id: UUID = field(default=None)
    target_property_type: str = "apartment"
    budget_min: float = 0.0
    budget_max: float = 0.0
    preferred_districts: List[str] = field(default_factory=list)


@dataclass
class Client(AggregateRoot):
    """A-4 Client aggregate root (app.clients)."""
    full_name: str = ""
    phone: str = ""
    email: Optional[str] = None
    status: str = "lead"  # 'lead' | 'active' | 'archived'
    assigned_realtor_id: Optional[UUID] = None
    preferences: Optional[ClientPreference] = None

    def qualify(self, realtor_id: UUID) -> None:
        self.status = "active"
        self.assigned_realtor_id = realtor_id
        self.increment_version()

    def set_preferences(self, pref: ClientPreference) -> None:
        self.preferences = pref
        self.increment_version()


@dataclass
class Counterparty(AggregateRoot):
    """A-5 Counterparty aggregate root (app.counterparties)."""
    name: str = ""
    counterparty_type: str = "legal_entity"  # 'individual' | 'legal_entity' | 'bank' | 'notary'
    inn: Optional[str] = None
    ogrn: Optional[str] = None
    contact_person: str = ""
    phone: str = ""


class ClientRepository(Repository[Client]):
    """Repository protocol for Client aggregate."""
    async def get_by_phone(self, tenant_id: UUID, phone: str) -> Optional[Client]: ...


class CounterpartyRepository(Repository[Counterparty]):
    """Repository protocol for Counterparty aggregate."""
    async def get_by_inn(self, tenant_id: UUID, inn: str) -> Optional[Counterparty]: ...
