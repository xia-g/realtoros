"""Платёжный домен: четыре слоя учёта денег (см. docs/architecture/payments/)."""

from backend.application.payment_domain.classification import (
    AssessmentDecision,
    classify_payment,
)
from backend.application.payment_domain.projection import TaxProjection
from backend.application.payment_domain.recording import (
    PaymentInput,
    PaymentRecordingService,
    RecordingResult,
)
from backend.application.payment_domain.vattreatment import VATTreatmentService

__all__ = [
    "AssessmentDecision",
    "PaymentInput",
    "PaymentRecordingService",
    "RecordingResult",
    "TaxProjection",
    "VATTreatmentService",
    "classify_payment",
]
