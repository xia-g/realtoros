"""Organization infrastructure package — SQLAlchemy adapters + composition root.

Repository adapters implement the stdlib-only ports from
``backend.services.organization.repositories``. They flush, never commit;
application services own transaction boundaries (convention: ``get_session``
commits).

Composition root (OM.P3): ``build_membership_read_ports`` wires the frozen B5
read contracts (``OrganizationMembershipReader`` → ``MembershipQueryService``,
``RolePoolResolver`` → ``RolePoolResolverService``) from a session. B5 consumes
these through ``backend/services/automation/ports.py`` (re-export, I27) — no
scheduler enablement, no AssignmentService, no feature-flag change (the
``automation.assignment-strategy`` flag stays ``deal_scoped`` until B5 G6).
The wiring is a pure factory — no global singleton, no circular imports.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from backend.infrastructure.organization.repositories.membership_repository import (
    SQLAlchemyOrganizationMembershipRepository,
)
from backend.services.organization.role_pool import RolePoolResolverService
from backend.services.organization.service import MembershipQueryService

__all__ = [
    "SQLAlchemyOrganizationMembershipRepository",
    "build_membership_read_ports",
]


def build_membership_read_ports(
    session: AsyncSession,
) -> tuple[MembershipQueryService, RolePoolResolverService]:
    """Composition-root factory: session → (Reader, RolePoolResolver).

    Both ports share ONE ``MembershipQueryService`` (the single read path,
    I27) backed by the SQLAlchemy repository bound to ``session``. The
    resolver is a stateless adapter over the reader. Reads see the caller's
    transaction (read-your-writes inside the assignment tx) — eligibility is
    never evaluated before commit of the lifecycle write that produced it.

    Returns:
        (MembershipQueryService, RolePoolResolverService) — satisfies the
        frozen ``OrganizationMembershipReader`` and ``RolePoolResolver``
        protocols respectively (proven by the OM.P3 protocol-compat tests).
    """
    repository = SQLAlchemyOrganizationMembershipRepository(session)
    reader = MembershipQueryService(repository)
    role_pool = RolePoolResolverService(reader)
    return reader, role_pool
