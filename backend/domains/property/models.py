"""D05 Property & D06 Listing domain: A-7 Property aggregate."""
from dataclasses import dataclass, field
from typing import List, Optional
from uuid import UUID
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class CadastralReference(Entity):
    property_id: UUID = field(default=None)
    cadastral_number: str = ""
    verified: bool = False


@dataclass
class PropertyRight(Entity):
    property_id: UUID = field(default=None)
    owner_name: str = ""
    right_type: str = "ownership"  # 'ownership' | 'lease' | 'encumbrance'
    share_fraction: str = "1/1"


@dataclass
class Listing(Entity):
    property_id: UUID = field(default=None)
    price: float = 0.0
    status: str = "draft"  # 'draft' | 'active' | 'sold' | 'withdrawn'


@dataclass
class Property(AggregateRoot):
    """A-7 Property aggregate root (app.properties)."""
    address: str = ""
    property_type: str = "apartment"  # 'apartment' | 'house' | 'land' | 'commercial'
    total_area_sqm: float = 0.0
    cadastral_references: List[CadastralReference] = field(default_factory=list)
    property_rights: List[PropertyRight] = field(default_factory=list)
    listings: List[Listing] = field(default_factory=list)

    def add_cadastral(self, number: str) -> CadastralReference:
        if ":" not in number:
            raise ValueError(f"Invalid Russian cadastral format: {number}")
        cad = CadastralReference(property_id=self.id, cadastral_number=number)
        self.cadastral_references.append(cad)
        self.increment_version()
        return cad

    def create_listing(self, price: float) -> Listing:
        if price <= 0:
            raise ValueError("Listing price must be strictly positive")
        lst = Listing(property_id=self.id, price=price, status="active")
        self.listings.append(lst)
        self.increment_version()
        return lst


class PropertyRepository(Repository[Property]):
    """Repository protocol for Property aggregate."""
    async def get_by_cadastral(self, tenant_id: UUID, cadastral_number: str) -> Optional[Property]: ...
