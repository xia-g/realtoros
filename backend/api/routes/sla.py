"""SLA exposure — minimal supported production surface (Sprint 6B remediation).

The full Sprint 6B router (``backend.api.routes.sprint6b``) declares its own
``prefix="/api/v1"`` and was never mounted into the production router
(``backend/api/router.py``) — its endpoints were implemented but not exposed
through the production API (INTEGRATION BUG).

Per the minimal-surface rule, ONLY the supported SLA-create path is re-exposed
here, reusing the EXISTING thin-adapter handler (``create_deal_sla``) unchanged
— no business logic is duplicated or modified (SLAService/SLARepository/
sla_service.py are untouched; only exposure).

Decision (2026-08-22): the rest of sprint6b (playbooks, stakeholders, health,
actions, copilot, document-validation) stays UNREGISTERED — those endpoints are
sprint-era code with stub-quality services and were never validated against
production invariants. See docs/sprints/sprint_06b_deal_operations.md.
"""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.routes.sprint6b import create_deal_sla

router = APIRouter(tags=["Deal SLA"])

router.add_api_route(
    "/sla/{deal_id}/create",
    create_deal_sla,
    methods=["POST"],
    summary="Create an SLA for a deal (Sprint 6B supported path)",
)
