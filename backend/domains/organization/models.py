"""D02 Organization domain: A-2 Organization and A-3 Tenant aggregates."""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4
from backend.domains.shared.models import AggregateRoot, Entity
from backend.domains.shared.repository import Repository


@dataclass
class Team(Entity):
    organization_id: UUID = field(default=None)
    name: str = ""


@dataclass
class Workspace(Entity):
    organization_id: UUID = field(default=None)
    name: str = ""
    slug: str = ""


@dataclass
class BusinessOwnership(Entity):
    organization_id: UUID = field(default=None)
    owner_user_id: UUID = field(default=None)
    share_percent: float = 100.0


@dataclass
class Membership(Entity):
    organization_id: UUID = field(default=None)
    user_id: UUID = field(default=None)
    role: str = "realtor"


@dataclass
class Organization(AggregateRoot):
    """A-2 Organization aggregate root (app.organizations)."""
    name: str = ""
    inn: str = ""
    kpp: Optional[str] = None
    legal_name: str = ""
    legal_form: str = "LLC"
    legal_address: Dict[str, Any] = field(default_factory=dict)
    teams: List[Team] = field(default_factory=list)
    workspaces: List[Workspace] = field(default_factory=list)
    ownership: List[BusinessOwnership] = field(default_factory=list)
    memberships: List[Membership] = field(default_factory=list)

    def add_team(self, name: str) -> Team:
        team = Team(organization_id=self.id, name=name)
        self.teams.append(team)
        self.increment_version()
        return team

    def add_workspace(self, name: str, slug: str) -> Workspace:
        ws = Workspace(organization_id=self.id, name=name, slug=slug)
        self.workspaces.append(ws)
        self.increment_version()
        return ws


@dataclass
class Tenant(AggregateRoot):
    """A-3 Tenant aggregate root (public.tenants)."""
    name: str = ""
    slug: str = ""
    is_active: bool = True
    config_settings: dict = field(default_factory=dict)

    def update_settings(self, new_settings: dict) -> None:
        self.config_settings.update(new_settings)
        self.increment_version()


class OrganizationRepository(Repository[Organization]):
    """Repository protocol for Organization aggregate."""
    async def get_by_inn(self, tenant_id: UUID, inn: str) -> Optional[Organization]: ...


class TenantRepository(Repository[Tenant]):
    """Repository protocol for Tenant aggregate."""
    async def get_by_slug(self, slug: str) -> Optional[Tenant]: ...
