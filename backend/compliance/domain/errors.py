"""Domain-specific exceptions for Organization Profile.

Чистые Python исключения — 0 зависимостей от фреймворков.
Все наследуются от OrganizationProfileError.
"""

from __future__ import annotations

from uuid import UUID


class OrganizationProfileError(Exception):
    """Base exception for all Organization Profile domain errors."""

    def __init__(self, message: str, code: str | None = None) -> None:
        self.code = code or self.__class__.__name__
        super().__init__(message)


class OrganizationNotFoundError(OrganizationProfileError):
    """Organization not found by the given identifier."""

    def __init__(self, organization_id: UUID) -> None:
        self.organization_id = organization_id
        super().__init__(
            message=f"Organization not found: {organization_id}",
            code="organization_not_found",
        )


class DuplicateInnError(OrganizationProfileError):
    """Organization with this INN already exists."""

    def __init__(self, inn: str) -> None:
        self.inn = inn
        super().__init__(
            message=f"Organization with INN {inn} already exists",
            code="duplicate_inn",
        )


class OrganizationArchivedError(OrganizationProfileError):
    """Operation cannot be performed on an archived organization."""

    def __init__(self, organization_id: UUID) -> None:
        self.organization_id = organization_id
        super().__init__(
            message=f"Organization {organization_id} is archived",
            code="organization_archived",
        )


class InvalidInnError(OrganizationProfileError):
    """INN format is invalid for the given entity type."""

    def __init__(self, inn: str, detail: str = "") -> None:
        self.inn = inn
        msg = f"Invalid INN: '{inn}'"
        if detail:
            msg += f" — {detail}"
        super().__init__(message=msg, code="invalid_inn")


class InvalidNameError(OrganizationProfileError):
    """Organization name is invalid (empty or too long)."""

    def __init__(self, name: str, detail: str = "") -> None:
        self.name = name
        msg = f"Invalid organization name: '{name[:50]}'"
        if detail:
            msg += f" — {detail}"
        super().__init__(message=msg, code="invalid_name")


class OptimisticLockError(OrganizationProfileError):
    """Version mismatch — the record was modified by another transaction."""

    def __init__(self, organization_id: UUID, expected_version: int) -> None:
        self.organization_id = organization_id
        self.expected_version = expected_version
        super().__init__(
            message=f"Optimistic lock conflict for {organization_id}: "
            f"expected version {expected_version}",
            code="optimistic_lock",
        )
