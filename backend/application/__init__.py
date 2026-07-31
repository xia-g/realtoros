"""Application layer — use cases and DTOs.

DealApplicationService is the canonical entry point for deal operations.
API routes delegate to this service — they never contain business logic (Freeze v2 I7).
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
)

__all__ = [
    "DealApplicationService",
    "DealResponse",
    "DealFilters",
    "TimelineEvent",
    "CheckpointResponse",
    "PromoteToDealRequest",
    "PromoteToDealResponse",
    "StatusTransitionRequest",
    "StatusTransitionResponse",
]
