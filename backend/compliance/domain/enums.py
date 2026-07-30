"""Organization Profile domain enums.

Чистые Python enums — 0 зависимостей от фреймворков.
Следуют proposal.md раздел 2 (Enums + RegionCode).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class EntityType(str, Enum):
    """Тип субъекта налогообложения.

    INDIVIDUAL — Индивидуальный предприниматель (ИП)
    LEGAL — Юридическое лицо (ООО, АО, etc.)
    """

    INDIVIDUAL = "individual"
    LEGAL = "legal"


class TaxRegime(str, Enum):
    """Налоговый режим организации.

    Следует proposal.md, расширяя до полного списка:
    OSN — Общая система налогообложения (ОСНО)
    USN_INCOME — УСН "Доходы" 6%
    USN_INCOME_MINUS_EXPENSES — УСН "Доходы минус расходы" 15%
    ESHN — Единый сельскохозяйственный налог
    PATENT — Патентная система
    SELF_EMPLOYED — Самозанятый (НПД)
    NPD — Налог на профессиональный доход (альтернативное название)
    """

    OSN = "osn"
    USN_INCOME = "usn_income"
    USN_INCOME_MINUS_EXPENSES = "usn_income_minus_expenses"
    ESHN = "eshn"
    PATENT = "patent"
    SELF_EMPLOYED = "self_employed"
    NPD = "npd"


class ReportingPeriod(str, Enum):
    """Период отчётности.

    MONTHLY — ежемесячно (НДС, НДФЛ)
    QUARTERLY — ежеквартально (УСН, ЕСХН, большинство деклараций)
    YEARLY — ежегодно (имущественные налоги, итоговая декларация)
    """

    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class OrganizationStatus(str, Enum):
    """Статус организации в системе Compliance.

    ACTIVE — организация активна, участвует в проверках eligibility
    ARCHIVED — организация архивирована (soft-delete), не участвует в проверках
    """

    ACTIVE = "active"
    ARCHIVED = "archived"


class RegionSystem(str, Enum):
    """Система кодирования региона.

    FIAS — Федеральная информационная адресная система
    OKATO — Общероссийский классификатор объектов административно-территориального деления
    OKTMO — Общероссийский классификатор территорий муниципальных образований
    ISO — ISO 3166-2 (международный)
    """

    FIAS = "fias"
    OKATO = "okato"
    OKTMO = "oktmo"
    ISO = "iso"


@dataclass(frozen=True)
class RegionCode:
    """Нормализованный код региона.

    Решает проблему нормализации: СПб, Санкт-Петербург, Saint Petersburg,
    78, RU-SPE — всё это один регион.

    Атрибуты:
        code: Нормализованный код (например "78" или "RU-SPE")
        system: Система кодирования (okato, oktmo, iso, fias)
    """

    code: str
    system: RegionSystem = RegionSystem.OKATO

    def __post_init__(self) -> None:
        if not self.code or len(self.code) > 20:
            raise ValueError(f"Invalid region code: '{self.code}' (max 20 chars)")
