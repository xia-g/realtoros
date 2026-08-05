"""OrganizationProfile — core domain entity.

@dataclass(frozen=True) — immutable identity.
Обновление только через dataclasses.replace().
0 зависимостей от фреймворков (чистый Python).
0 зависимостей от application слоя (Clock не импортируется).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any

from compliance.domain.enums import (
    EntityType,
    OrganizationStatus,
    RegionSystem,
    ReportingPeriod,
    TaxRegime,
)
from compliance.domain.errors import (
    InvalidInnError,
    InvalidNameError,
)


def _validate_inn(inn: str, entity_type: EntityType) -> None:
    """Validate INN format.

    - Должен содержать только цифры
    - Для ЮЛ (LEGAL): 10 цифр
    - Для ИП (INDIVIDUAL): 12 цифр

    TODO: INNValidator.validate_checksum() — реализовать после Stream 1,
    когда будет определён точный алгоритм проверки контрольной суммы.
    """
    if not inn.isdigit():
        raise InvalidInnError(inn, "INN must contain only digits")

    if entity_type == EntityType.LEGAL:
        if len(inn) != 10:
            raise InvalidInnError(
                inn, f"Legal entity INN must be 10 digits, got {len(inn)}"
            )
    elif entity_type == EntityType.INDIVIDUAL:
        if len(inn) != 12:
            raise InvalidInnError(
                inn, f"Individual INN must be 12 digits, got {len(inn)}"
            )


def _validate_name(name: str) -> None:
    """Validate organization name: non-empty, max 500 chars."""
    if not name or not name.strip():
        raise InvalidNameError(name, "Name must not be empty")
    if len(name) > 500:
        raise InvalidNameError(
            name, f"Name must not exceed 500 characters, got {len(name)}"
        )


@dataclass(frozen=True)
class OrganizationProfile:
    """Единая карточка организации для Compliance Layer.

    Содержит Compliance-значимые поля, достаточные для
    Eligibility Engine, Rules Catalog, Dependency Engine.

    Не содержит:
    - Юридические реквизиты (KPP, OGRN, bank) — в public.companies
    - CEO / contact info — в public.companies
    - Legal address — в public.companies
    """

    # ── Identity ─────────────────────────────────────────────────
    organization_id: uuid.UUID
    name: str
    entity_type: EntityType
    inn: str
    tax_regime: TaxRegime

    # ── Compliance fields ────────────────────────────────────────
    has_employees: bool
    has_vat: bool
    region_code: str
    region_system: RegionSystem
    reporting_period: ReportingPeriod

    # ── Audit ────────────────────────────────────────────────────
    created_by: str
    updated_by: str
    source: str  # default / manual / import / law
    created_at: datetime
    updated_at: datetime

    # ── Settings: только редко используемые параметры ────────────
    settings: dict[str, Any] = field(default_factory=dict)

    # ── Optimistic lock ──────────────────────────────────────────
    version: int = 1

    # ── Lifecycle ─────────────────────────────────────────────────
    status: OrganizationStatus = OrganizationStatus.ACTIVE
    archived_at: datetime | None = None

    def __post_init__(self) -> None:
        """Validate domain invariants on construction."""
        _validate_name(self.name)
        _validate_inn(self.inn, self.entity_type)

        if self.version < 1:
            raise ValueError(f"Version must be >= 1, got {self.version}")

    def with_update(
        self,
        *,
        updated_by: str,
        updated_at: datetime | None = None,
        **changes: Any,
    ) -> OrganizationProfile:
        """Create a new version with partial updates using replace().

        Использует dataclasses.replace() вместо setattr
        — frozen dataclass гарантирует immutable identity.

        Args:
            updated_by: Кто произвёл изменение.
            updated_at: Когда произошло изменение (если None — берётся utc now).
            **changes: Поля для обновления.
        """
        # Validate inn if changed
        if "inn" in changes:
            new_entity_type = changes.get("entity_type", self.entity_type)
            _validate_inn(changes["inn"], new_entity_type)

        # Validate name if changed
        if "name" in changes:
            _validate_name(changes["name"])

        now = updated_at or datetime.now(timezone.utc)

        updates: dict[str, Any] = {
            "version": self.version + 1,
            "updated_by": updated_by,
            "updated_at": now,
            **changes,
        }

        return replace(self, **updates)

    def archive(
        self,
        *,
        updated_by: str,
        archived_at: datetime | None = None,
    ) -> OrganizationProfile:
        """Soft-delete: mark as archived (заменяет физическое удаление).

        Возвращает новую frozen копию с archived_at и статусом ARCHIVED.
        """
        ts = archived_at or datetime.now(timezone.utc)
        return replace(
            self,
            status=OrganizationStatus.ARCHIVED,
            archived_at=ts,
            version=self.version + 1,
            updated_at=ts,
            updated_by=updated_by,
        )
