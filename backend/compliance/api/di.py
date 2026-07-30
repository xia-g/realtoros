"""FastAPI dependency injection for Organization Profile.

Provides OrganizationProfileService via FastAPI Depends.
"""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import get_session
from compliance.application.interfaces import UTCClock
from compliance.application.services import OrganizationProfileService
from compliance.infrastructure.persistence.repository import (
    SQLAlchemyOrganizationProfileRepository,
)


async def get_organization_service(
    session: AsyncSession = Depends(get_session),
) -> OrganizationProfileService:
    """FastAPI dependency — provides OrganizationProfileService.

    Wires together:
      - SQLAlchemy session (from backend.dependencies)
      - SQLAlchemyOrganizationProfileRepository
      - UTCClock
    """
    repo = SQLAlchemyOrganizationProfileRepository(session)
    clock = UTCClock()
    return OrganizationProfileService(repo=repo, clock=clock)
