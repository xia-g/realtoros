"""OrganizationMember — ``public.organization_members`` (ADR-054 §5.1, freeze I16–I30).

Sole writer: OrganizationMembershipService (I18). org/user IMMUTABLE (I19);
no hard delete — final state = archived (I20). UNIQUE(organization_id, user_id)
(I17), status CHECK (I21), version for optimistic concurrency (I22),
TIMESTAMPTZ (I18), FK RESTRICT/SET NULL — audit history is never cascade-deleted
(I30). Mirrors migration 053 exactly.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.models.base import Base, TimestampMixin, UUIDMixin


class OrganizationMember(UUIDMixin, TimestampMixin, Base):
    """Organization membership aggregate row (ADR-054 §5.1)."""

    __tablename__ = "organization_members"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'suspended', 'revoked', 'archived')",
            name="ck_org_members_status",
        ),
        # Lifecycle timestamp consistency (freeze §4): each timestamp is set only
        # by its transition; archived requires prior revoke (freeze §7).
        CheckConstraint(
            "(status = 'active' AND suspended_at IS NULL AND revoked_at IS NULL AND archived_at IS NULL)"
            " OR (status = 'suspended' AND suspended_at IS NOT NULL AND revoked_at IS NULL AND archived_at IS NULL)"
            " OR (status = 'revoked' AND revoked_at IS NOT NULL AND archived_at IS NULL)"
            " OR (status = 'archived' AND archived_at IS NOT NULL AND revoked_at IS NOT NULL)",
            name="ck_org_members_lifecycle_timestamps",
        ),
        UniqueConstraint(
            "organization_id", "user_id", name="uq_org_members_org_user"
        ),
        Index("ix_org_members_org_status", "organization_id", "status"),
        Index(
            "ix_org_members_org_role",
            "organization_id",
            "role_code",
            "status",
        ),
        Index("ix_org_members_user", "user_id"),
    )

    # -- identity / immutability (I19) ---------------------------------- #
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "compliance.organization_profiles.organization_id", ondelete="RESTRICT"
        ),
        nullable=False,
        comment="FK to compliance.organization_profiles — immutable (I19)",
    )
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        comment="FK to users — immutable (I19)",
    )

    # -- role / status (I21/I25) ---------------------------------------- #
    role_code: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="org role code — registry-validated, NOT DB CHECK (I25)",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default=text("'active'"),
        comment="active | suspended | revoked | archived (I21)",
    )

    # -- lifecycle timestamps (freeze §4) -------------------------------- #
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
        comment="create = active; joined_at set on create (I18)",
    )
    suspended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # -- optimistic concurrency (I22) ------------------------------------ #
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )

    # -- provenance (I26/§10 system actor) -------------------------------- #
    created_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="actor — NULL = system actor (I28)",
    )
    updated_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    source: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        server_default=text("'api'"),
        comment="api | import | system (provenance)",
    )
