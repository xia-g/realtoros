"""MCP deal governance tools — P5.5 Deal Governance Foundation.

Provides:
- check_deal_completeness: assess a deal against its checklist + document requirements
- validate_document_package: check which required docs are missing
- get_regulation: search regulations by query and trust level
- check_deal_status: check overall deal status (compliance + risk)
- get_next_actions: recommended next actions from compliance gaps + risk
- check_deal_risks: assess deal risks (ownership, minors, mortgage, restrictions)
- get_regulation_updates: recent regulation updates from official sources

All session-backed tools open a single short-lived AsyncSession per call via
_run_with_compliance(); no session is created at import time.
"""

from __future__ import annotations

import asyncio
import json
from uuid import UUID

from backend.database import async_session_factory, engine
from backend.models.deal import Deal
from backend.services.compliance_service import ComplianceService
from backend.services.regulation_service import RegulationService
from backend.services.risk_assessment_service import RiskAssessmentService
from backend.services.regulation_sync_service import RegulationSyncService

# Session-independent services can be module-level singletons.
_regulation_svc = RegulationService()
_risk_svc = RiskAssessmentService()
_reg_sync = RegulationSyncService()


def _run_with_compliance(async_coro_func):
    """Run an async coroutine function with a fresh ComplianceService bound to a
    short-lived session.

    ``async_coro_func`` must be an ``async def`` taking the service as its first
    argument. A new AsyncSession is created per call and closed afterwards; no
    global session is created and no session-dependent service is instantiated
    at import time.
    """
    async def _inner():
        try:
            async with async_session_factory() as session:
                service = ComplianceService(session)
                return await async_coro_func(service)
        finally:
            # Each call runs in its own short-lived event loop (asyncio.run).
            # Dispose the shared engine afterwards so pooled connections bound
            # to this loop are not reused from a later, different loop.
            await engine.dispose()

    return asyncio.run(_inner())


# ─── Deal Governance tools (P5.5) ─────────────────────────


def check_deal_completeness(
    deal_id: str,
    deal_type: str = "SALE_APARTMENT",
    completed_checkpoints: list[str] | None = None,
    uploaded_documents: list[str] | None = None,
) -> str:
    """Check a deal's compliance completeness.

    Loads the persisted deal, reads its document requirements via the canonical
    ComplianceService, and reports a completeness score plus the specific
    missing required document types.

    Args:
        deal_id: UUID of the deal.
        deal_type: Accepted for schema compatibility; NOT used. The persisted
            deal's own ``deal_type`` is authoritative (read from the database).
            Passing a different value does not change the result.
        completed_checkpoints: Accepted for schema compatibility; NOT used. The
            actual checkpoint state is read from the database. Passing a value
            does not change the result.
        uploaded_documents: Accepted for schema compatibility; NOT used. The
            actual document state is read from the database. Passing a value
            does not change the result.

    Returns:
        JSON string: {compliance_score, missing_items, stage_summary} or
        {"error": ...} for invalid/unknown deals.
    """
    try:
        deal_uuid = UUID(str(deal_id))
    except (ValueError, TypeError, AttributeError):
        return json.dumps({"error": "Invalid deal_id format"}, ensure_ascii=False, indent=2)

    async def _inner(svc: ComplianceService):
        deal = await svc.session.get(Deal, deal_uuid)
        if deal is None:
            return {"error": "Deal not found"}

        reqs = await svc.required_documents(deal)
        missing = [r.document_type for r in reqs if r.required and not r.uploaded]
        total_required = sum(1 for r in reqs if r.required)
        uploaded_valid = sum(1 for r in reqs if r.required and r.uploaded)
        compliance_score = (
            int((uploaded_valid / total_required) * 100) if total_required > 0 else 100
        )
        return {
            "compliance_score": compliance_score,
            "missing_items": missing,
            "stage_summary": {
                "status": deal.status,
                "lifecycle_stage": getattr(deal, "lifecycle_stage", None),
            },
        }

    result = _run_with_compliance(_inner)
    return json.dumps(result, ensure_ascii=False, indent=2)


def validate_document_package(deal_type: str, uploaded_documents: list[str]) -> str:
    """Validate a document package for a deal type.

    Compares the supplied list of document types against the canonical
    document_requirements table for the given deal type (plus the global "any"
    requirements).

    Args:
        deal_type: SALE_APARTMENT, MORTGAGE, or RENT.
        uploaded_documents: list of uploaded document types.

    Returns:
        JSON: {completeness, missing_required, missing_recommended}.
    """
    async def _inner(svc: ComplianceService):
        from sqlalchemy import text

        rows = await svc.session.execute(
            text(
                """
                SELECT dr.document_type, dr.is_required
                FROM document_requirements dr
                WHERE dr.deal_type = :deal_type OR dr.deal_type = 'any'
                ORDER BY dr.sort_order
                """
            ),
            {"deal_type": deal_type},
        )
        reqs = [
            {"document_type": row["document_type"], "is_required": row["is_required"]}
            for row in rows.mappings().all()
        ]

        if not reqs:
            return {
                "error": (
                    f"No document requirements defined for deal_type "
                    f"'{deal_type}'"
                ),
                "deal_type": deal_type,
            }

        uploaded_set = set(uploaded_documents or [])

        missing_required: list[str] = []
        missing_recommended: list[str] = []
        for req in reqs:
            if req["document_type"] in uploaded_set:
                continue
            if req["is_required"]:
                missing_required.append(req["document_type"])
            else:
                missing_recommended.append(req["document_type"])

        total_required = sum(1 for r in reqs if r["is_required"])
        uploaded_required = total_required - len(missing_required)
        completeness = (
            int((uploaded_required / total_required) * 100) if total_required > 0 else 100
        )
        return {
            "completeness": completeness,
            "missing_required": missing_required,
            "missing_recommended": missing_recommended,
        }

    result = _run_with_compliance(_inner)
    return json.dumps(result, ensure_ascii=False, indent=2)


def get_regulation(query: str, min_trust: str = "COMMUNITY", limit: int = 5) -> str:
    """Search regulations by query.

    Args:
        query: search text
        min_trust: minimum trust level (OFFICIAL > VERIFIED > COMMUNITY > LLM_GENERATED)
        limit: max results

    Returns:
        JSON list of matching regulations
    """
    results = asyncio.run(
        _regulation_svc.search_regulations(query=query, min_trust=min_trust, limit=limit)
    )
    return json.dumps(results, ensure_ascii=False, indent=2)


# ─── Sprint 5 Deal Copilot Tools ──────────────────────────


def check_deal_status(deal_id: str, deal_type: str = "SALE_APARTMENT") -> str:
    """Check overall deal status: workflow stage + compliance + risk.

    Args:
        deal_id: UUID of the deal.
        deal_type: Accepted for schema compatibility; NOT used. The persisted
            deal's own ``deal_type`` is authoritative (read from the database).

    Returns:
        JSON: {compliance: {score, missing_items, stage_summary}, risk: {level, score, reasons}}.
    """
    try:
        deal_uuid = UUID(str(deal_id))
    except (ValueError, TypeError, AttributeError):
        return json.dumps({"error": "Invalid deal_id format"}, ensure_ascii=False, indent=2)

    async def _inner(svc: ComplianceService):
        deal = await svc.session.get(Deal, deal_uuid)
        if deal is None:
            return {"error": "Deal not found"}

        reqs = await svc.required_documents(deal)
        missing = [r.document_type for r in reqs if r.required and not r.uploaded]
        total_required = sum(1 for r in reqs if r.required)
        uploaded_valid = sum(1 for r in reqs if r.required and r.uploaded)
        compliance_score = (
            int((uploaded_valid / total_required) * 100) if total_required > 0 else 100
        )

        risk_dict = await _risk_svc.evaluate_deal(deal_uuid)
        return {
            "compliance": {
                "score": compliance_score,
                "missing_items": missing,
                "stage_summary": {
                    "status": deal.status,
                    "lifecycle_stage": getattr(deal, "lifecycle_stage", None),
                },
            },
            "risk": {
                "level": risk_dict.get("risk_level", "LOW"),
                "score": risk_dict.get("risk_score", 0),
                "reasons": risk_dict.get("reasons", []),
            },
        }

    result = _run_with_compliance(_inner)
    return json.dumps(result, ensure_ascii=False, indent=2)


def check_deal_risks(deal_id: str) -> str:
    """Assess deal risks: ownership, minors, mortgage, restrictions.

    Rejects malformed identifiers and verifies the deal exists before
    assessing risk.

    Returns:
        JSON: {deal_id, risk_level, risk_score, reasons, recommendations}.
    """
    try:
        deal_uuid = UUID(str(deal_id))
    except (ValueError, TypeError, AttributeError):
        return json.dumps({"error": "Invalid deal_id format"}, ensure_ascii=False, indent=2)

    async def _inner(svc: ComplianceService):
        deal = await svc.session.get(Deal, deal_uuid)
        if deal is None:
            return {"error": "Deal not found"}
        risk_dict = await _risk_svc.evaluate_deal(deal_uuid)
        return {
            "deal_id": str(deal_uuid),
            "risk_level": risk_dict.get("risk_level", "LOW"),
            "risk_score": risk_dict.get("risk_score", 0),
            "reasons": risk_dict.get("reasons", []),
            "recommendations": risk_dict.get("recommendations", []),
        }

    result = _run_with_compliance(_inner)
    return json.dumps(result, ensure_ascii=False, indent=2)


def get_regulation_updates(source: str = "", since_days: int = 7) -> str:
    """Get recent regulation updates from official sources.

    Args:
        source: Росреестр, ФНС, Минфин, Правительство РФ, Госдума
        since_days: look back period in days (must be a non-negative integer).

    Returns:
        JSON: {"updates": [...], "since_days": int, "window_applied": bool,
        "note": str} or {"error": ...} for an invalid ``since_days``.

    Compatibility note (P0-B.4): ``since_days`` was previously accepted and
    echoed back as if applied, but the underlying ``RegulationSyncService``
    (``fetch_updates(source)``) takes no time-window argument and is currently a
    stub returning no timestamped items. Rather than silently implying a filter
    that does not exist, the response now states ``window_applied`` explicitly.
    The parameter is validated for type/bounds so callers get a clear error
    instead of a silent no-op.
    """
    # Validate since_days: must be an int (bool is an int subclass — reject it),
    # non-negative. Anything else is a caller error, not a silent no-op.
    if isinstance(since_days, bool) or not isinstance(since_days, int):
        return json.dumps(
            {"error": "since_days must be a non-negative integer"},
            ensure_ascii=False,
            indent=2,
        )
    if since_days < 0:
        return json.dumps(
            {"error": "since_days must be a non-negative integer"},
            ensure_ascii=False,
            indent=2,
        )

    async def _inner():
        sources = [source] if source else RegulationSyncService.SOURCES
        results = []
        for s in sources:
            results.append(await _reg_sync.fetch_updates(s))
        return {
            "updates": results,
            "since_days": since_days,
            # The upstream source applies no time window yet (stub) and returns
            # no timestamped items, so a filter cannot be honoured here.
            "window_applied": False,
            "note": (
                "since_days validated but not applied: the regulation sync "
                "source returns no timestamped items yet (stub)."
            ),
        }

    result = asyncio.run(_inner())
    return json.dumps(result, ensure_ascii=False, indent=2)


def get_next_actions(deal_id: str, deal_type: str = "SALE_APARTMENT") -> str:
    """Get recommended next actions for a deal based on compliance gaps.

    Args:
        deal_id: UUID of the deal.
        deal_type: Accepted for schema compatibility; NOT used. The persisted
            deal's own ``deal_type`` is authoritative (read from the database).

    Returns:
        JSON: {deal_id, compliance_score, risk_level, missing_items,
        next_actions, estimated_completion_days}.
    """
    try:
        deal_uuid = UUID(str(deal_id))
    except (ValueError, TypeError, AttributeError):
        return json.dumps({"error": "Invalid deal_id format"}, ensure_ascii=False, indent=2)

    async def _inner(svc: ComplianceService):
        deal = await svc.session.get(Deal, deal_uuid)
        if deal is None:
            return {"error": "Deal not found"}

        reqs = await svc.required_documents(deal)
        missing = [r.document_type for r in reqs if r.required and not r.uploaded]
        total_required = sum(1 for r in reqs if r.required)
        uploaded_valid = sum(1 for r in reqs if r.required and r.uploaded)
        compliance_score = (
            int((uploaded_valid / total_required) * 100) if total_required > 0 else 100
        )

        risk_dict = await _risk_svc.evaluate_deal(deal_uuid)
        risk_level = risk_dict.get("risk_level", "LOW")

        next_actions = [f"Загрузить {doc_type}" for doc_type in missing]
        if risk_level in ("HIGH", "CRITICAL"):
            next_actions.insert(0, f"Требуется юр. проверка ({risk_level})")

        estimated_days = max(len(missing), 1) + (3 if risk_level == "HIGH" else 1)

        return {
            "deal_id": str(deal_uuid),
            "compliance_score": compliance_score,
            "risk_level": risk_level,
            "missing_items": missing,
            "next_actions": next_actions,
            "estimated_completion_days": estimated_days,
        }

    result = _run_with_compliance(_inner)
    return json.dumps(result, ensure_ascii=False, indent=2)
