"""Document intake adapter-bridge (Stage 1, Gate A = C).

Two tables exist and both stay. This module is the single place that states
**who owns what**, so the duplication cannot silently drift:

``public.document_intake`` — lifecycle owner
    status (``UPLOADED → VALIDATED → ACCEPTED → …``), pipeline_stage,
    storage_uri, promoted_deal_id.

``accounting.document_intake`` — OCR/booking owner
    status (``pending | processed | completed``), classification, confidence,
    extracted_text/extracted_fields, final_type, events_created,
    obligations_created, warnings, confidence_auto_promoted.

Neither table is "the" source of truth for the other's status. Reads that need
both must go from the owning column and use the explicit mapping below; there is
deliberately no automatic coercion of unknown values.

This module performs no I/O. Wiring readers through it is incremental; the
first users are the two write paths (``documents.py`` dual write and the OCR job
completion in ``uploads.py``).
"""

from __future__ import annotations

from types import MappingProxyType

# ── accounting.document_intake status vocabulary (owner: OCR/booking) ──────
ACCOUNTING_STATUS_PENDING = "pending"
ACCOUNTING_STATUS_COMPLETED = "completed"
ACCOUNTING_STATUS_PROCESSED = "processed"
ACCOUNTING_STATUSES = frozenset(
    {ACCOUNTING_STATUS_PENDING, ACCOUNTING_STATUS_COMPLETED, ACCOUNTING_STATUS_PROCESSED}
)

# ── public.document_intake lifecycle vocabulary (owner: document lifecycle) ─
PUBLIC_STATUS_UPLOADED = "UPLOADED"
PUBLIC_STATUS_VALIDATED = "VALIDATED"
PUBLIC_STATUS_ACCEPTED = "ACCEPTED"

#: Column ownership. ``SHARED`` marks the identity/tenant columns that must be
#: written identically by both tables (single transaction, see documents.py).
PUBLIC = "public.document_intake"
ACCOUNTING = "accounting.document_intake"
SHARED = "shared"

FIELD_OWNER = MappingProxyType(
    {
        "id": SHARED,  # same doc_id on both sides
        "organization_id": SHARED,
        "company_id": SHARED,  # resolved from tenant (P0), never from the client
        "status": "split",  # see status maps below
        "file_name": SHARED,
        "file_hash": SHARED,
        "file_size": SHARED,
        "mime_type": SHARED,
        "uploaded_at": PUBLIC,
        "uploaded_by": PUBLIC,
        "pipeline_stage": PUBLIC,
        "storage_uri": PUBLIC,
        "page_count": PUBLIC,
        "metadata": PUBLIC,
        "profile": PUBLIC,
        "promoted_deal_id": PUBLIC,
        "classification": ACCOUNTING,
        "confidence": ACCOUNTING,
        "extracted_text": ACCOUNTING,
        "extracted_fields": ACCOUNTING,
        "warnings": ACCOUNTING,
        "final_type": ACCOUNTING,
        "events_created": ACCOUNTING,
        "obligations_created": ACCOUNTING,
        "confidence_auto_promoted": ACCOUNTING,
        "created_at": "split",  # each table timestamps its own row
    }
)

#: Explicit technical bridge. Only pairs exercised by current code are mapped;
#: anything else raises instead of guessing.
_TO_PUBLIC = MappingProxyType(
    {
        ACCOUNTING_STATUS_PENDING: PUBLIC_STATUS_UPLOADED,
        ACCOUNTING_STATUS_COMPLETED: PUBLIC_STATUS_VALIDATED,
    }
)
_TO_ACCOUNTING = MappingProxyType(
    {
        PUBLIC_STATUS_UPLOADED: ACCOUNTING_STATUS_PENDING,
        PUBLIC_STATUS_VALIDATED: ACCOUNTING_STATUS_PENDING,
        PUBLIC_STATUS_ACCEPTED: ACCOUNTING_STATUS_COMPLETED,
    }
)


class UnmappedStatusError(KeyError):
    """Raised when a status has no owned, reviewed mapping."""


def public_status_for(accounting_status: str) -> str:
    """Map an accounting (OCR/booking) status onto the public lifecycle axis."""
    try:
        return _TO_PUBLIC[accounting_status]
    except KeyError:
        raise UnmappedStatusError(
            f"no public lifecycle mapping for accounting status {accounting_status!r}"
        ) from None


def accounting_status_for(public_status: str) -> str:
    """Map a public lifecycle status onto the accounting (OCR/booking) axis."""
    try:
        return _TO_ACCOUNTING[public_status]
    except KeyError:
        raise UnmappedStatusError(
            f"no accounting mapping for public lifecycle status {public_status!r}"
        ) from None


__all__ = [
    "ACCOUNTING",
    "ACCOUNTING_STATUSES",
    "ACCOUNTING_STATUS_COMPLETED",
    "ACCOUNTING_STATUS_PENDING",
    "ACCOUNTING_STATUS_PROCESSED",
    "FIELD_OWNER",
    "PUBLIC",
    "PUBLIC_STATUS_ACCEPTED",
    "PUBLIC_STATUS_UPLOADED",
    "PUBLIC_STATUS_VALIDATED",
    "SHARED",
    "UnmappedStatusError",
    "accounting_status_for",
    "public_status_for",
]
