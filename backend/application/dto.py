"""Application-layer DTOs for Deal operations.

These are the contracts between the API and the Application Service.
Domain models are never exposed to API routes directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


# ═══════════════════════════════════════════════════════════════════
# Enum types
# ═══════════════════════════════════════════════════════════════════


class DocumentRole(str, StrEnum):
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


class RequirementStatus(str, StrEnum):
    REQUESTED = "requested"
    UPLOADED = "uploaded"
    VERIFIED = "verified"
    REJECTED = "rejected"
    WAIVED = "waived"


class ConfidenceLevel(str, StrEnum):
    AUTO_PROMOTE = "auto_promote"
    REVIEW_REQUIRED = "review_required"
    MANUAL_CLASSIFICATION = "manual_classification"


class AccountingIntent(str, StrEnum):
    POSTABLE = "postable"
    NON_POSTABLE = "non_postable"


class LifecycleStage(str, StrEnum):
    DEAL_CANDIDATE = "deal_candidate"
    DOCUMENT_REVIEW = "document_review"
    READY_FOR_ACCOUNTING = "ready_for_accounting"
    COMPLETED = "completed"


# ═══════════════════════════════════════════════════════════════════
# Request DTOs
# ═══════════════════════════════════════════════════════════════════


@dataclass
class PromoteToDealRequest:
    """Request to promote a document to a deal."""

    document_id: str


@dataclass
class DealFilters:
    """Filters for listing deals."""

    page: int = 1
    page_size: int = 50
    status: str | None = None
    deal_type: str | None = None
    lifecycle_stage: str | None = None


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
