"""What to do with an analysed document: create a deal, attach to an existing one, or review.

Pipeline position::

    upload → OCR → analysis → deal resolution → **application plan (this module)** → executor

The planner is pure: it reads the analysis result (document type, confidence,
review state) and the read-only deal resolution (attach / review / create) and
decides one of four actions. It never touches the database — the executor
``backend.application.post_ocr_apply_service`` carries the plan out.

Gates (all must pass before any business write):

- analysis finished in LLM mode with ``review_state == "auto"``;
- overall confidence >= ``min_confidence`` (setting ``ai.post_ocr.apply.min_confidence``);
- document type is not ``other``/``unknown``;
- the resolution score for ``auto_attach`` is >= ``attach_min_score``
  (setting ``ai.post_ocr.apply.attach_min_score``).

Anything short of that becomes ``REVIEW``: the document stays in intake, the
candidates are returned to the caller and no deal, document link, client or
accounting row is written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

APPLY_MODES = ("off", "dry_run", "apply")

#: Document types that never create or attach a deal on their own.
NON_DEAL_DOCUMENT_TYPES = frozenset({"other", "unknown", ""})


class ApplyAction(str, Enum):
    CREATE_DEAL = "create_deal"
    ATTACH_TO_DEAL = "attach_to_deal"
    REVIEW = "review"
    SKIP = "skip"  # mode == "off"


@dataclass(frozen=True)
class ApplyDecision:
    """The planner's verdict — the executor's only input."""

    action: ApplyAction
    mode: str
    document_type: str = ""
    confidence: float = 0.0
    deal_id: str | None = None
    score: float = 0.0
    candidates_count: int = 0
    reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def writes(self) -> bool:
        """True only when the executor may change business data."""
        return self.mode == "apply" and self.action in (
            ApplyAction.CREATE_DEAL,
            ApplyAction.ATTACH_TO_DEAL,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.value,
            "mode": self.mode,
            "document_type": self.document_type,
            "confidence": round(self.confidence, 3),
            "deal_id": self.deal_id,
            "score": round(self.score, 2),
            "candidates_count": self.candidates_count,
            "reasons": list(self.reasons),
        }


def plan_application(
    analysis: Mapping[str, Any] | None,
    resolution: Mapping[str, Any] | None,
    *,
    mode: str = "apply",
    min_confidence: float = 0.85,
    attach_min_score: float = 95.0,
    property_id: str | None = None,
    transaction_price: float | None = None,
) -> ApplyDecision:
    """Decide create / attach / review for one analysed document."""
    if mode not in APPLY_MODES:
        raise ValueError(f"unknown apply mode: {mode!r}")

    analysis = analysis or {}
    doc_type = str(analysis.get("document_type") or analysis.get("final_type") or "").lower()
    confidence = _as_float(analysis.get("overall_confidence"))
    if not confidence:
        confidence = _as_float((analysis.get("confidence") or {}).get("document_type"))

    if mode == "off":
        return ApplyDecision(
            action=ApplyAction.SKIP,
            mode=mode,
            document_type=doc_type,
            confidence=confidence,
            reasons=("mode_off",),
        )

    resolution = resolution or {}
    decision = str(resolution.get("decision") or "").lower()
    score = _as_float(resolution.get("score"))
    deal_id = resolution.get("matched_deal_id") or None
    candidates_count = int(resolution.get("candidate_count") or 0)

    def review(*reasons: str) -> ApplyDecision:
        return ApplyDecision(
            action=ApplyAction.REVIEW,
            mode=mode,
            document_type=doc_type,
            confidence=confidence,
            deal_id=deal_id if decision == "review_required" else None,
            score=score,
            candidates_count=candidates_count,
            reasons=reasons,
        )

    if doc_type in NON_DEAL_DOCUMENT_TYPES:
        return review("document_type_not_deal")
    if str(analysis.get("analysis_mode") or "llm") != "llm":
        return review("analysis_mode_not_llm")
    routing = analysis.get("routing") if isinstance(analysis.get("routing"), Mapping) else {}
    review_state = str(analysis.get("review_state") or routing.get("review_state") or "").lower()
    if not review_state:
        review_state = "auto" if analysis.get("needs_review") is False else "manual"
    if review_state != "auto":
        return review(f"review_state_{review_state}")
    if confidence < min_confidence:
        return review(f"confidence_below_{min_confidence:.2f}")

    if decision == "auto_attach":
        if not deal_id:
            return review("attach_without_deal_id")
        if score < attach_min_score:
            return review(f"attach_score_below_{attach_min_score:.1f}")
        return ApplyDecision(
            action=ApplyAction.ATTACH_TO_DEAL,
            mode=mode,
            document_type=doc_type,
            confidence=confidence,
            deal_id=str(deal_id),
            score=score,
            candidates_count=candidates_count,
            reasons=("resolved_existing_deal",),
        )

    if decision == "review_required":
        return review("resolution_ambiguous")

    # create_new_deal, no resolution at all, or an unknown decision: the
    # document starts a new deal — the analysis gates above are the safeguard.
    # A canonical deal cannot exist without an owned property and a positive
    # price, so a write is downgraded to review when either fact is missing.
    if mode == "apply":
        if not property_id:
            return review("property_unresolved")
        if _as_float(transaction_price) <= 0:
            return review("price_unresolved")
    reason = "no_match" if decision == "create_new_deal" else "no_resolution"
    return ApplyDecision(
        action=ApplyAction.CREATE_DEAL,
        mode=mode,
        document_type=doc_type,
        confidence=confidence,
        score=score,
        candidates_count=candidates_count,
        reasons=(reason,),
    )


def _as_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
