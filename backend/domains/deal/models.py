"""D07 Deal domain: A-8 Deal aggregate root for canonical ``app.deals``.

The aggregate mirrors the frozen canonical table (C02/C03). Field names are the
column names: ``deal_stage``, ``property_id``, ``lead_agent_id`` and
``transaction_price``. There is no ``status`` field — a deal has one stage, and
``app.deals`` has no status column.
"""
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Dict, Optional, Tuple
from uuid import UUID

from backend.domains.shared.models import AggregateRoot
from backend.domains.shared.repository import Repository
from backend.platform.errors.base import DomainInvariantError

# Canonical CHECK (deal_stage IN (...)) — exactly these eight values.
DEAL_STAGES: Tuple[str, ...] = (
    "INITIATION",
    "VERIFICATION",
    "MORTGAGE",
    "REGISTRATION",
    "CLOSING",
    "COMPLETED",
    "CANCELLED",
    "ARCHIVED",
)

ALLOWED_STAGE_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    "INITIATION": ("VERIFICATION", "MORTGAGE", "CANCELLED"),
    "VERIFICATION": ("MORTGAGE", "REGISTRATION", "CANCELLED"),
    "MORTGAGE": ("REGISTRATION", "CLOSING", "CANCELLED"),
    "REGISTRATION": ("CLOSING", "CANCELLED"),
    "CLOSING": ("COMPLETED", "CANCELLED"),
    "COMPLETED": ("ARCHIVED",),
    "CANCELLED": (),
    "ARCHIVED": (),
}


def _as_money(value: object, field_name: str) -> Optional[Decimal]:
    """Coerce a value to Decimal without losing precision through binary float."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise DomainInvariantError(f"Deal.{field_name} must be a decimal amount, got {value!r}.")


@dataclass
class Deal(AggregateRoot):
    """A-8 Deal aggregate root persisted to ``app.deals``."""

    __table_args__ = {"schema": "app"}

    deal_number: str = ""
    deal_stage: str = "INITIATION"
    property_id: Optional[UUID] = None
    lead_agent_id: Optional[UUID] = None
    transaction_price: Decimal = Decimal("0")
    deposit_amount: Optional[Decimal] = None
    commission_expected: Optional[Decimal] = None
    commission_agreed: Optional[Decimal] = None
    target_closing_date: Optional[date] = None
    actual_closing_date: Optional[date] = None
    cancellation_reason: Optional[str] = None

    def __post_init__(self) -> None:
        self.transaction_price = _as_money(self.transaction_price, "transaction_price")
        self.deposit_amount = _as_money(self.deposit_amount, "deposit_amount")
        self.commission_expected = _as_money(self.commission_expected, "commission_expected")
        self.commission_agreed = _as_money(self.commission_agreed, "commission_agreed")
        self.validate_canonical_fields()

    def validate_canonical_fields(self) -> None:
        """Enforce the NOT NULL / CHECK columns of ``app.deals`` before any write."""
        missing = [
            name
            for name in ("tenant_id", "property_id", "lead_agent_id")
            if getattr(self, name) is None
        ]
        if missing:
            raise DomainInvariantError(
                "Deal is missing canonical app.deals NOT NULL fields: " + ", ".join(missing) + "."
            )
        if not str(self.deal_number or "").strip():
            raise DomainInvariantError("Deal.deal_number is required (app.deals.deal_number NOT NULL).")
        if self.deal_stage not in DEAL_STAGES:
            raise DomainInvariantError(
                f"Unknown deal stage '{self.deal_stage}'. Canonical stages: {', '.join(DEAL_STAGES)}."
            )
        if self.transaction_price is None or self.transaction_price <= 0:
            raise DomainInvariantError(
                "Deal.transaction_price must be greater than zero (app.deals ck_deals_price)."
            )

    def advance_stage(self, target_stage: str, cancellation_reason: Optional[str] = None) -> None:
        """Move the deal to the next canonical stage, enforcing the transition graph."""
        if target_stage not in DEAL_STAGES:
            raise DomainInvariantError(
                f"Unknown deal stage '{target_stage}'. Canonical stages: {', '.join(DEAL_STAGES)}."
            )
        if target_stage not in ALLOWED_STAGE_TRANSITIONS.get(self.deal_stage, ()):
            raise DomainInvariantError(
                f"Invalid deal stage transition: cannot move from '{self.deal_stage}' to '{target_stage}'."
            )

        self.deal_stage = target_stage
        if target_stage == "CANCELLED":
            if cancellation_reason:
                self.cancellation_reason = cancellation_reason
        elif target_stage == "COMPLETED" and self.actual_closing_date is None:
            self.actual_closing_date = datetime.now(timezone.utc).date()
        self.increment_version()


class DealRepository(Repository[Deal]):
    """Repository protocol for Deal aggregate."""
    async def get_by_deal_number(self, tenant_id: UUID, deal_number: str) -> Optional[Deal]: ...
