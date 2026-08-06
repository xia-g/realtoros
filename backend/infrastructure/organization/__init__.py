"""Organization infrastructure package — SQLAlchemy adapters.

Repository adapters implement the stdlib-only ports from
``backend.services.organization.repositories``. They flush, never commit;
application services own transaction boundaries (convention: ``get_session``
commits).
"""

from backend.infrastructure.organization.repositories.membership_repository import (
    SQLAlchemyOrganizationMembershipRepository,
)

__all__ = ["SQLAlchemyOrganizationMembershipRepository"]
