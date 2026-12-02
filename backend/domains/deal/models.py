"""D07 Deal domain: A-8 Deal aggregate root for canonical ``app.deals``.

The aggregate mirrors the frozen canonical table (C02/C03). Field names are the
column names: ``deal_stage``, ``property_id``, ``lead_agent_id`` and
``transaction_price``. There is no ``status`` field — a deal has one stage, and
``app.deals`` has no status column.
"""
from dataclasses import dataclass
from datetime import date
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

# Stages in which the deal is finished. The canonical DDL has no column that
# states this, so the set lives with the stage list — the SLA overdue scan and
# the dashboard both import it instead of keeping their own copies.
CLOSED_DEAL_STAGES: Tuple[str, ...] = ("COMPLETED", "CANCELLED", "ARCHIVED")

# The canonical DDL fixes the eight deal_stage values but defines NO edges
# between them. The minimal graph below is the Owner-approved lifecycle
# (P-5, 2026-12-01): a single forward chain through the five working stages,
# a terminal close, and the two exits. No skipping, no going back; ARCHIVED is
# final. Every other edge stays refused.
APPROVED_STAGE_TRANSITIONS: Dict[str, Tuple[str, ...]] = {
    "INITIATION": ("VERIFICATION", "CANCELLED"),
    "VERIFICATION": ("MORTGAGE", "CANCELLED"),
    "MORTGAGE": ("REGISTRATION", "CANCELLED"),
    "REGISTRATION": ("CLOSING", "CANCELLED"),
    "CLOSING": ("COMPLETED", "CANCELLED"),
    "COMPLETED": ("ARCHIVED",),
    "CANCELLED": ("ARCHIVED",),
    "ARCHIVED": (),
}


def assert_stage_transition_approved(current_stage: str, target_stage: str) -> None:
    """Refuse a stage edge that the Owner has not approved.

    Shared by the aggregate and the ORM-backed status endpoint so both enforce
    the same policy.
    """
    if target_stage not in DEAL_STAGES:
        raise DomainInvariantError(
            f"Unknown deal stage '{target_stage}'. Canonical stages: {', '.join(DEAL_STAGES)}."
        )
    if target_stage not in APPROVED_STAGE_TRANSITIONS.get(current_stage, ()):
        raise DomainInvariantError(
            f"Deal stage transition '{current_stage}' -> '{target_stage}' is not approved: "
            f"allowed from '{current_stage}': "
            f"{', '.join(APPROVED_STAGE_TRANSITIONS.get(current_stage, ())) or 'none (final stage)'}."
        )


def _assert_numeric_15_2(value: Optional[Decimal], field_name: str) -> None:
    """Reject amounts that do not fit the DDL's ``NUMERIC(15, 2)`` columns.

    The database would round a third decimal and overflow above 13 integer
    digits; both are data changes the caller must not get silently, so the
    aggregate refuses them before persistence.
    """
    if value is None:
        return
    if value.as_tuple().exponent < -2:
        raise DomainInvariantError(
            f"Deal.{field_name} has more than 2 decimal places (app.deals NUMERIC(15, 2))."
        )
    if value.adjusted() > 12:
        raise DomainInvariantError(
            f"Deal.{field_name} exceeds NUMERIC(15, 2): at most 13 integer digits."
        )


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
        _assert_numeric_15_2(self.transaction_price, "transaction_price")
        _assert_numeric_15_2(self.deposit_amount, "deposit_amount")
        _assert_numeric_15_2(self.commission_expected, "commission_expected")
        _assert_numeric_15_2(self.commission_agreed, "commission_agreed")

    def advance_stage(self, target_stage: str, cancellation_reason: Optional[str] = None) -> None:
        """Move the deal to an approved stage.

        Only edges present in ``APPROVED_STAGE_TRANSITIONS`` are allowed — the
        Owner-approved minimal graph (P-5): one forward chain through the five
        working stages, ``COMPLETED``, and ``ARCHIVED`` as the final state.
        Every other edge is refused rather than guessed.
        """
        if target_stage not in DEAL_STAGES:
            raise DomainInvariantError(
                f"Unknown deal stage '{target_stage}'. Canonical stages: {', '.join(DEAL_STAGES)}."
            )
        assert_stage_transition_approved(self.deal_stage, target_stage)

        self.deal_stage = target_stage
        if target_stage == "CANCELLED" and cancellation_reason:
            self.cancellation_reason = cancellation_reason
        self.increment_version()


class DealRepository(Repository[Deal]):
    """Repository protocol for Deal aggregate."""
    async def get_by_deal_number(self, tenant_id: UUID, deal_number: str) -> Optional[Deal]: ...
