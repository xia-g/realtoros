"""D10 Regulatory domain: A-13 TaxRegime aggregate (Subject to L-001..L-007 legal gates)."""
from dataclasses import dataclass
from uuid import UUID
from backend.domains.shared.models import AggregateRoot
from backend.domains.shared.repository import Repository


@dataclass
class TaxRegime(AggregateRoot):
    """A-13 TaxRegime aggregate root (app.tax_regimes).
    
    Regulated Russian taxation rules (OSNO, USN 6%, USN 15%, NPD, Patent).
    """
    regime_code: str = "USN_6"  # 'OSNO' | 'USN_6' | 'USN_15' | 'NPD' | 'PATENT'
    tax_rate_percent: float = 6.0
    ndfl_deduction_applicable: bool = False
    description: str = "Упрощенная система налогообложения (доходы)"


class TaxRegimeRepository(Repository[TaxRegime]):
    """Repository protocol for TaxRegime aggregate."""
    async def get_by_code(self, tenant_id: UUID, code: str) -> TaxRegime: ...
