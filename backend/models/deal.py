from __future__ import annotations

from datetime import date, datetime
import logging

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base
from backend.models.base import UUIDMixin, TimestampMixin

_lifecycle_guard_logger = logging.getLogger(__name__)


class Deal(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "deals"

    deal_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="initiated", nullable=False)
    lifecycle_stage: Mapped[str] = mapped_column(String(20), default="deal_candidate", nullable=False)
    property_id = mapped_column(ForeignKey("properties.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    price: Mapped[float] = mapped_column(Numeric(15, 2), nullable=False)
    price_currency: Mapped[str] = mapped_column(String(3), default="RUB", nullable=False)
    commission: Mapped[float | None] = mapped_column(Numeric(15, 2), default=0, nullable=True)
    commission_percent: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    deposit_amount: Mapped[float | None] = mapped_column(Numeric(15, 2), nullable=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    closing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    source: Mapped[str] = mapped_column(String(50), default="other", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by = mapped_column(ForeignKey("users.id"), nullable=False)
    organization_id = mapped_column(
        ForeignKey("compliance.organization_profiles.organization_id", ondelete="SET NULL"),
        nullable=True,
        default=None,
        comment="FK to compliance.organization_profiles — Product Layer linkage",
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, default=None)

    property: Mapped["Property"] = relationship("Property", back_populates="deals")  # noqa: F821
    participants: Mapped[list["DealParticipant"]] = relationship("DealParticipant", back_populates="deal", cascade="all, delete-orphan")  # noqa: F821
    creator: Mapped["User"] = relationship("User", back_populates="deals_created", foreign_keys=[created_by])  # noqa: F821
    documents: Mapped[list["Document"]] = relationship("Document", back_populates="deal")  # noqa: F821
    communications: Mapped[list["Communication"]] = relationship("Communication", back_populates="deal")  # noqa: F821
    tasks: Mapped[list["Task"]] = relationship("Task", back_populates="deal")  # noqa: F821
    checkpoints: Mapped[list["DealCheckpoint"]] = relationship("DealCheckpoint", back_populates="deal", cascade="all, delete-orphan")  # noqa: F821
    workflows: Mapped[list["DealWorkflow"]] = relationship("DealWorkflow", back_populates="deal", cascade="all, delete-orphan")  # noqa: F821

    # Guard fields that MUST be mutated through DealLifecycleService
    _GUARDED_FIELDS = frozenset({"status", "lifecycle_stage"})

    def __setattr__(self, name: str, value: object) -> None:
        """Intercept direct mutations to guard against bypassing the lifecycle service.

        Direct writes to ``status`` or ``lifecycle_stage`` are flagged with a
        warning — all mutations should route through DealLifecycleService.
        The legit caller (DealLifecycleService itself) is exempt because it
        sets these fields as part of the validated transition.

        Guard only activates after SQLAlchemy has fully initialized the instance
        (``_sa_instance_state`` present) to avoid false positives during object
        construction and ORM loading.
        """
        if (
            name in self._GUARDED_FIELDS
            and "_sa_instance_state" in self.__dict__
            and value != getattr(self, name, None)
        ):
            # Check if this is called from DealLifecycleService (authorized)
            import inspect

            caller_frame = inspect.currentframe()
            authorized = False
            if caller_frame is not None:
                caller = caller_frame.f_back
                if caller is not None:
                    authorized = "deal_lifecycle_service" in caller.f_code.co_filename

            if not authorized:
                _lifecycle_guard_logger.warning(
                    "Direct deal.%s mutation detected — use DealLifecycleService.transition() "
                    "or DealLifecycleService.transition_lifecycle()",
                    name,
                )
        super().__setattr__(name, value)
