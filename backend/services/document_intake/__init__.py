"""Document intake contracts — two tables, explicit ownership (Gate A = C)."""

from backend.services.document_intake.adapter import (  # noqa: F401
    ACCOUNTING_STATUS_COMPLETED,
    ACCOUNTING_STATUS_PENDING,
    ACCOUNTING_STATUS_PROCESSED,
    FIELD_OWNER,
    PUBLIC_STATUS_ACCEPTED,
    PUBLIC_STATUS_UPLOADED,
    PUBLIC_STATUS_VALIDATED,
    UnmappedStatusError,
    accounting_status_for,
    public_status_for,
)

__all__ = [
    "ACCOUNTING_STATUS_COMPLETED",
    "ACCOUNTING_STATUS_PENDING",
    "ACCOUNTING_STATUS_PROCESSED",
    "FIELD_OWNER",
    "PUBLIC_STATUS_ACCEPTED",
    "PUBLIC_STATUS_UPLOADED",
    "PUBLIC_STATUS_VALIDATED",
    "UnmappedStatusError",
    "accounting_status_for",
    "public_status_for",
]
