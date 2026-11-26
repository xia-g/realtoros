"""D16 Compliance domain: A-14 ComplianceCheck and A-15 RiskScore (Subject to L-001..L-007)."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional, Dict, Any
from uuid import UUID
from backend.domains.shared.models import AggregateRoot
from backend.domains.shared.repository import Repository


@dataclass
class ComplianceCheck(AggregateRoot):
    """A-14 ComplianceCheck aggregate root (app.compliance_check_results).
    
    Append-only compliance inspection record.
    """
    deal_id: Optional[UUID] = None
    client_id: Optional[UUID] = None
    check_type: str = "115_FZ_AML"  # '115_FZ_AML' | '152_FZ_PII' | 'ROSREESTR_VALIDATION'
    verdict: str = "passed"  # 'passed' | 'warning' | 'blocked'
    checked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    findings_summary: str = ""
    evidence_payload: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RiskScore(AggregateRoot):
    """A-15 RiskScore aggregate root (app.risk_scores)."""
    deal_id: UUID = field(default=None)
    overall_score: float = 0.0  # 0.0 (safe) to 1.0 (critical risk)
    risk_factors: Dict[str, float] = field(default_factory=dict)
    calculated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class ComplianceCheckRepository(Repository[ComplianceCheck]): ...
class RiskScoreRepository(Repository[RiskScore]): ...
