"""Application layer — use cases and DTOs.

DealApplicationService is the canonical entry point for deal operations.
OrganizationApplicationService wraps compliance OrganizationProfileService.
WorkflowApplicationService orchestrates DealLifecycleService + Playbook + Checkpoint.
DocumentApplicationService manages deal document attachments.
API routes delegate to these services — they never contain business logic (Freeze v2 I7).
"""

from backend.application.deal_application_service import DealApplicationService
from backend.application.dto import (
    DealResponse,
    DealFilters,
    TimelineEvent,
    CheckpointResponse,
    PromoteToDealRequest,
    PromoteToDealResponse,
    StatusTransitionRequest,
    StatusTransitionResponse,
    PaginatedDealResponse,
    DealStatus,
    DealType,
    LifecycleStage,
    DocumentRole,
    RequirementStatus,
    ConfidenceLevel,
    AccountingIntent,
)
from backend.application.organization_application_service import (
    OrganizationApplicationService,
    OrganizationResponse,
    OrganizationUpsertRequest,
    OrganizationFilters,
)
from backend.application.workflow_application_service import (
    WorkflowApplicationService,
    WorkflowResponse,
    AdvanceWorkflowRequest,
    WorkflowStage,
    WorkflowCheckpoint,
    WorkflowSLA,
)
from backend.application.document_application_service import (
    DocumentApplicationService,
    DocumentResponse,
    AttachDocumentRequest,
)

__all__ = [
    # Deal
    "DealApplicationService",
    "DealResponse",
    "DealFilters",
    "TimelineEvent",
    "CheckpointResponse",
    "PromoteToDealRequest",
    "PromoteToDealResponse",
    "StatusTransitionRequest",
    "StatusTransitionResponse",
    "PaginatedDealResponse",
    "DealStatus",
    "DealType",
    "LifecycleStage",
    "DocumentRole",
    "RequirementStatus",
    "ConfidenceLevel",
    "AccountingIntent",
    # Organization
    "OrganizationApplicationService",
    "OrganizationResponse",
    "OrganizationUpsertRequest",
    "OrganizationFilters",
    # Workflow
    "WorkflowApplicationService",
    "WorkflowResponse",
    "AdvanceWorkflowRequest",
    "WorkflowStage",
    "WorkflowCheckpoint",
    "WorkflowSLA",
    # Document
    "DocumentApplicationService",
    "DocumentResponse",
    "AttachDocumentRequest",
]
