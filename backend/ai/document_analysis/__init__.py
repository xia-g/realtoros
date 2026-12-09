"""Document analysis stage (post-OCR): Tesseract text → Qwen4 → validated JSON.

See :mod:`.schema` for the contract and :mod:`.analyzer` for the merge policy.
"""

from .analyzer import DocumentAnalyzer
from .routing import build_routing
from .schema import (
    SCHEMA_VERSION,
    AnalysisResult,
    DocumentType,
    MoneyAmount,
    NextStep,
    Obligation,
    Organization,
    Person,
    Property,
    Routing,
)

__all__ = [
    "SCHEMA_VERSION",
    "AnalysisResult",
    "DocumentAnalyzer",
    "DocumentType",
    "MoneyAmount",
    "NextStep",
    "Obligation",
    "Organization",
    "Person",
    "Property",
    "Routing",
    "build_routing",
]
