"""Application Commands — чистые dataclass'ы (не Pydantic).

Слой между API DTO и Domain.
ApplicationService принимает Command, а не API-схему (Pydantic).
Это изолирует Application от FastAPI/Pydantic и позволяет
тестировать use cases без HTTP-контекста.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

from compliance.domain.enums import EntityType, RegionSystem, ReportingPeriod, TaxRegime


@dataclass
class CreateOrganizationCommand:
    """Command to create a new OrganizationProfile.

    organization_id — опционален, генерируется если не указан.
    """

    name: str
    entity_type: EntityType
    inn: str
    tax_regime: TaxRegime
    has_employees: bool = False
    has_vat: bool = False
    region_code: str = ""
    region_system: RegionSystem = RegionSystem.OKATO
    reporting_period: ReportingPeriod = ReportingPeriod.YEARLY
    settings: dict = field(default_factory=dict)

    # Identity
    organization_id: UUID | None = None

    # Audit
    created_by: str = ""
    source: str = "api"

    def get_or_create_id(self) -> UUID:
        """Return organization_id, generating a new UUID if None."""
        return self.organization_id or uuid4()


@dataclass
class UpdateOrganizationCommand:
    """Command to update an existing OrganizationProfile.

    Все поля опциональны — обновляются только переданные.
    """

    name: str | None = None
    entity_type: EntityType | None = None
    inn: str | None = None
    tax_regime: TaxRegime | None = None
    has_employees: bool | None = None
    has_vat: bool | None = None
    region_code: str | None = None
    region_system: RegionSystem | None = None
    reporting_period: ReportingPeriod | None = None
    settings: dict | None = None
    updated_by: str = ""


@dataclass
class ArchiveOrganizationCommand:
    """Command to archive (soft-delete) an OrganizationProfile."""

    organization_id: UUID
    updated_by: str = ""
