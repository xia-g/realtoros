from __future__ import annotations

from datetime import date, datetime
import logging
import uuid

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, String, Text, case, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base
from backend.models.base import UUIDMixin, TimestampMixin

_lifecycle_guard_logger = logging.getLogger(__name__)

# ADR-042 status vocabulary → canonical app.deals.deal_stage value.
# The stage CHECK in the canonical DDL allows exactly these eight values.
DEAL_STATUS_TO_STAGE: dict[str, str] = {
    "initiated": "INITIATION",
    "verification": "VERIFICATION",
    "mortgage": "MORTGAGE",
    "registration": "REGISTRATION",
    "closing": "CLOSING",
    "completed": "COMPLETED",
    "cancelled": "CANCELLED",
    "archived": "ARCHIVED",
}
DEAL_STAGE_TO_STATUS: dict[str, str] = {
    stage: status for status, stage in DEAL_STATUS_TO_STAGE.items()
}

# ADR-042 lifecycle stage projected from status (read-only view; the canonical
# schema has no second dimension column — see C03 §A-8).
LIFECYCLE_STAGE_BY_STATUS: dict[str, str] = {
    "initiated": "deal_candidate",
    "verification": "document_review",
    "mortgage": "document_review",
    "registration": "ready_for_accounting",
    "closing": "ready_for_accounting",
    "completed": "completed",
}

# Lifecycle target → the canonical status it advances to.
DEAL_STATUS_BY_LIFECYCLE_STAGE: dict[str, str] = {
    "deal_candidate": "initiated",
    "document_review": "verification",
    "ready_for_accounting": "registration",
    "completed": "completed",
}


class Deal(UUIDMixin, TimestampMixin, Base):
    """Deal — aligned to canonical ``app.deals`` schema (Package C / C10, S7.16).

    Columns match the canonical bootstrap DDL exactly:
      deal_id, tenant_id, deal_number, deal_stage, property_id, lead_agent_id,
      transaction_price, deposit_amount, commission_expected, commission_agreed,
      target_closing_date, actual_closing_date, cancellation_reason, version,
      created_at, created_by, updated_at, updated_by, deleted_at.
    """

    __tablename__ = "deals"
    __table_args__ = {"schema": "app"}

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        name="deal_id",
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenants.tenant_id"), nullable=False
    )
    deal_number: Mapped[str] = mapped_column(String(64), nullable=False)
    deal_stage: Mapped[str] = mapped_column(
        String(32), nullable=False, default="INITIATION"
    )
    property_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("app.properties.property_id"), nullable=False
    )
    lead_agent_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.user_id"), nullable=False
    )
    transaction_price: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False)
    deposit_amount: Mapped[float | None] = mapped_column(
        Numeric(15, 2), nullable=True
    )
    commission_expected: Mapped[float | None] = mapped_column(
        Numeric(15, 2), nullable=True
    )
    commission_agreed: Mapped[float | None] = mapped_column(
        Numeric(15, 2), nullable=True
    )
    target_closing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    actual_closing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
    )
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.user_id"), nullable=True, default=None
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=datetime.utcnow,
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.user_id"), nullable=True, default=None
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    property: Mapped["Property"] = relationship(
        "Property", back_populates="deals"
    )  # noqa: F821
    participants: Mapped[list["DealParticipant"]] = relationship(
        "DealParticipant", back_populates="deal", cascade="all, delete-orphan"
    )  # noqa: F821
    creator: Mapped["User"] = relationship(
        "User", back_populates="deals_created", foreign_keys=[created_by],
        primaryjoin="foreign(Deal.created_by) == remote(User.id)",
    )  # noqa: F821
    documents: Mapped[list["Document"]] = relationship(
        "Document", back_populates="deal"
    )  # noqa: F821
    communications: Mapped[list["Communication"]] = relationship(
        "Communication", back_populates="deal"
    )  # noqa: F821
    tasks: Mapped[list["Task"]] = relationship(
        "Task", back_populates="deal"
    )  # noqa: F821
    checkpoints: Mapped[list["DealCheckpoint"]] = relationship(
        "DealCheckpoint", back_populates="deal", cascade="all, delete-orphan"
    )  # noqa: F821
    workflows: Mapped[list["DealWorkflow"]] = relationship(
        "DealWorkflow", back_populates="deal", cascade="all, delete-orphan"
    )  # noqa: F821

    # ── Canonical status / lifecycle projection ───────────────────
    # The canonical schema (C03 §A-8) has ONE stage column, ``deal_stage``,
    # with the uppercase vocabulary INITIATION..ARCHIVED. ADR-042's lowercase
    # ``status`` vocabulary is kept as the domain/API view and is derived
    # from (and written back to) ``deal_stage`` — there is no second column.

    @hybrid_property
    def status(self) -> str | None:
        """ADR-042 status derived from the canonical stage column."""
        return DEAL_STAGE_TO_STATUS.get((self.deal_stage or "").upper())

    @status.inplace.expression
    @classmethod
    def _status_expression(cls):
        return case(
            DEAL_STAGE_TO_STATUS,
            value=func.upper(cls.deal_stage),
            else_=None,
        )

    @status.setter
    def status(self, value: str) -> None:
        try:
            stage = DEAL_STATUS_TO_STAGE[value]
        except KeyError:
            raise ValueError(f"Unknown deal status: {value!r}") from None
        # Sanctioned route into the guarded column: suppress the guard warning.
        object.__setattr__(self, "_stage_write_authorized", True)
        try:
            self.deal_stage = stage
            # A stage change is a new version of the row (the domain aggregate
            # and app.deals.version agree on this); bump it through the same
            # sanctioned window so optimistic locking stays meaningful.
            self.version = (self.version or 1) + 1
        finally:
            object.__setattr__(self, "_stage_write_authorized", False)

    @hybrid_property
    def lifecycle_stage(self) -> str | None:
        """ADR-042 lifecycle stage projected from the canonical status.

        Read-only: the canonical schema has no separate lifecycle column, so a
        lifecycle transition advances ``deal_stage`` through
        DealLifecycleService.transition_lifecycle().
        """
        return LIFECYCLE_STAGE_BY_STATUS.get(self.status or "")

    # Guard fields that MUST be mutated through DealLifecycleService
    _GUARDED_FIELDS = frozenset({"deal_stage", "version"})

    def __setattr__(self, name: str, value: object) -> None:
        """Intercept direct mutations to guard against bypassing the lifecycle service."""
        if (
            name in self._GUARDED_FIELDS
            and "_sa_instance_state" in self.__dict__
            and value != getattr(self, name, None)
        ):
            import inspect

            caller_frame = inspect.currentframe()
            authorized = bool(self.__dict__.get("_stage_write_authorized"))
            if not authorized and caller_frame is not None:
                caller = caller_frame.f_back
                if caller is not None:
                    filename = caller.f_code.co_filename
                    # The lifecycle service owns deal_stage transitions.
                    authorized = "deal_lifecycle_service" in filename

            if not authorized:
                _lifecycle_guard_logger.warning(
                    "Direct deal.%s mutation detected — use DealLifecycleService.transition() "
                    "or DealLifecycleService.transition_lifecycle()",
                    name,
                )
        super().__setattr__(name, value)

