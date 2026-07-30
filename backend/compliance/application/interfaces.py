"""Application interfaces — Repository port, Clock abstraction.

Repository Contract — стабильный интерфейс, от которого зависят
Streams 2-11, а не от SQLAlchemy.

НИ ОДИН метод не делает commit() — транзакция в Application Service.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from uuid import UUID

from compliance.domain.models import OrganizationProfile


class Clock(ABC):
    """TimeProvider — inject вместо datetime.now().

    Позволяет:
    - Контролировать время в тестах
    - Не зависеть от datetime.now() в production
    - Воспроизводить баги по времени
    """

    @abstractmethod
    def now(self) -> datetime:
        """Return the current point in time."""
        ...


class UTCClock(Clock):
    """Production implementation — returns UTC now."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class IOrganizationProfileRepository(ABC):
    """Repository contract — stable interface for all downstream streams.

    Streams 2-11 зависят ТОЛЬКО от этого интерфейса, а не от SQLAlchemy.
    НИ ОДИН метод не делает commit() — транзакция в Application Service.
    """

    @abstractmethod
    async def add(self, profile: OrganizationProfile) -> OrganizationProfile:
        """Insert a new organization profile.
        Raises on duplicate PK. Does NOT commit.
        """
        ...

    @abstractmethod
    async def update(self, profile: OrganizationProfile) -> OrganizationProfile:
        """Update an existing organization profile.
        Raises OrganizationNotFoundError if not found. Does NOT commit.
        """
        ...

    @abstractmethod
    async def archive(self, organization_id: UUID) -> None:
        """Soft-delete — sets archived_at timestamp.
        Не физическое удаление. Does NOT commit.
        """
        ...

    @abstractmethod
    async def get(self, organization_id: UUID) -> OrganizationProfile | None:
        """Get organization by ID. Returns None if not found."""
        ...

    @abstractmethod
    async def get_or_raise(self, organization_id: UUID) -> OrganizationProfile:
        """Get organization by ID. Raises OrganizationNotFoundError if not found."""
        ...

    @abstractmethod
    async def find_by_inn(self, inn: str) -> OrganizationProfile | None:
        """Find organization by INN. Returns None if not found."""
        ...

    @abstractmethod
    async def exists(self, organization_id: UUID) -> bool:
        """Check if organization exists (not archived)."""
        ...

    @abstractmethod
    async def list(
        self, limit: int = 100, offset: int = 0
    ) -> list[OrganizationProfile]:
        """List all organizations with pagination."""
        ...
