"""Application-layer DTOs for Deal operations.

These are the contracts between the API and the Application Service.
Domain models are never exposed to API routes directly.

B4 Phase 3: Enhanced DealFilters with search, organization_id, property_id,
date range. Added PaginatedDealResponse for unified list responses.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Any


# ═══════════════════════════════════════════════════════════════════
# Enum types
# ═══════════════════════════════════════════════════════════════════


class DocumentRole(StrEnum):
    """Document role in a deal — maps document types to business roles."""

    SALE_CONTRACT = "sale_contract"
    TRANSFER_ACT = "transfer_act"
    EGRN_EXTRACT = "egrn_extract"
    PAYMENT_ORDER = "payment_order"
    INVOICE = "invoice"
    RECEIPT = "receipt"
    CERTIFICATE = "certificate"
    CADASTRAL = "cadastral"
    ADVANCE_REPORT = "advance_report"
    RECONCILIATION = "reconciliation"
    UNKNOWN = "unknown"


class RequirementStatus(StrEnum):
    """Status of a document requirement for a deal."""

    REQUESTED = "requested"
    UPLOADED = "uploaded"
    VERIFIED = "verified"
    REJECTED = "rejected"
    WAIVED = "waived"


class ConfidenceLevel(StrEnum):
    """Confidence level for document classification.

    AUTO_PROMOTE (>=0.90): auto-create deal.
    REVIEW_REQUIRED (>=0.70): manual review before deal creation.
    MANUAL_CLASSIFICATION (<0.70): document must be manually classified.
    """

    AUTO_PROMOTE = "auto_promote"
    REVIEW_REQUIRED = "review_required"
    MANUAL_CLASSIFICATION = "manual_classification"


class AccountingIntent(StrEnum):
    """Whether a document is postable (creates accounting entries)."""

    POSTABLE = "postable"
    NON_POSTABLE = "non_postable"


class LifecycleStage(StrEnum):
    """Deal lifecycle stages — maps to DealLifecycleService states."""

    DEAL_CANDIDATE = "deal_candidate"
    DOCUMENT_REVIEW = "document_review"
    READY_FOR_ACCOUNTING = "ready_for_accounting"
    COMPLETED = "completed"


class DealStatus(StrEnum):
    """Deal status — canonical state machine per ADR-042.

    Transitions (sole writer: DealLifecycleService):
      initiated → verification
      verification → mortgage | registration
      mortgage → registration
      registration → closing
      closing → completed
    Terminal: completed, cancelled
    """

    INITIATED = "initiated"
    VERIFICATION = "verification"
    MORTGAGE = "mortgage"
    REGISTRATION = "registration"
    CLOSING = "closing"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class DealType(StrEnum):
    """Deal type — business classification of the deal."""

    PURCHASE = "purchase"
    PAYMENT = "payment"
    REGISTRATION = "registration"
    EXPENSE = "expense"
    OTHER = "other"


# ═══════════════════════════════════════════════════════════════════
# Request DTOs
# ═══════════════════════════════════════════════════════════════════


@dataclass
class PromoteToDealRequest:
    """Request to promote a document to a deal."""

    document_id: str


@dataclass
class DealFilters:
    """Filters for listing deals (B4 Phase 3 — enhanced).

    Supports filtering by status, lifecycle stage, deal type,
    organization, property, date range, and full-text search.
    """

    page: int = 1
    page_size: int = 50
    status: str | None = None
    deal_type: str | None = None
    lifecycle_stage: str | None = None
    organization_id: str | None = None
    property_id: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    search: str | None = None  # Full-text: title, description, source


@dataclass
class StatusTransitionRequest:
    """Request to advance a deal's status."""

    target: str
    actor: str = "api"
    reason: str = ""


# ═══════════════════════════════════════════════════════════════════
# Response DTOs
# ═══════════════════════════════════════════════════════════════════


@dataclass
class DealResponse:
    """Standard deal response — returned by all deal endpoints."""

    id: str
    deal_type: str
    status: str
    deal_stage: str | None = None
    deal_number: str | None = None
    lifecycle_stage: str | None = None
    property_id: str | None = None
    title: str = ""
    description: str | None = None
    price: float | None = None
    price_currency: str | None = None
    commission: float | None = None
    commission_percent: float | None = None
    deposit_amount: float | None = None
    start_date: str | None = None
    end_date: str | None = None
    closing_date: str | None = None
    source: str | None = None
    notes: str | None = None
    created_by: str | None = None
    organization_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


@dataclass
class PromoteToDealResponse:
    """Response from promote-to-deal operation."""

    deal_id: str
    status: str  # "created" or "existing"
    deal_type: str | None = None
    deal_title: str | None = None
    deal_stage: str | None = None
    document_type: str | None = None
    document_role: str | None = None
    document_confidence: float | None = None
    confidence_level: str | None = None
    accounting_intent: str | None = None
    auto_promoted: bool = False
    price: float = 0.0
    counterparty: str = ""
    parties: list[dict] = field(default_factory=list)
    organization_id: str | None = None
    document_requirements: list[dict] = field(default_factory=list)
    missing_count: int = 0


@dataclass
class RequirementResponse:
    """Response for a single document requirement."""

    package_id: str
    requirement_id: str
    document_role: str
    status: str
    verified: bool
    document_id: str
    label: str
    document_type: str
    is_required: bool
    attached_at: str | None = None


@dataclass
class TimelineEvent:
    """Timeline event for a deal."""

    event_id: str
    event_type: str
    title: str
    description: str | None = None
    metadata: dict | None = None
    created_at: str | None = None


@dataclass
class CheckpointResponse:
    """Checkpoint for a deal."""

    id: str
    deal_id: str
    stage: str
    checkpoint_key: str
    label: str
    description: str | None = None
    is_required: bool = True
    is_completed: bool = False
    sort_order: int = 0
    completed_at: str | None = None
    completed_by: str | None = None


@dataclass
class StatusTransitionResponse:
    """Response from a status transition."""

    id: str
    status: str
    lifecycle_stage: str
    allowed_next: list[str] = field(default_factory=list)


@dataclass
class PaginatedDealResponse:
    """Unified paginated list response for deals (B4 Phase 3).

    Format: ``{"items": [...], "total": N, "limit": 20, "offset": 0}``
    All list endpoints use this contract for consistency.
    """

    items: list[DealResponse]
    total: int
    limit: int
    offset: int
