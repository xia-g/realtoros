"""Workflow-start exposure — minimal supported production surface (INTEGRATION BUG fix).

The Sprint 5 router (``backend.api.routes.sprint5``) declares its own
``prefix="/api/v1/deals/{deal_id}/workflow"`` and was never mounted into the
production router (``backend/api/router.py``) — its endpoints were implemented
but not exposed through the production API (INTEGRATION BUG, same class as the
sprint6b SLA-create fix, commit e5a111f).

Per the minimal-surface rule, ONLY the supported workflow-start path is
re-exposed here, reusing the EXISTING thin-adapter handler (``start_workflow``)
unchanged — no business logic is duplicated or modified (WorkflowService /
SLAService / sla_service.py / playbook_repository.py are untouched; only
exposure).

Why NOT the full sprint5.workflow_router:
- it carries its own ``/api/v1`` prefix, which would double to
  ``/api/v1/api/v1/...`` (FastAPI cannot strip a child prefix);
- its GET "" and POST /advance collide with the already-registered
  ``deal_workflow_router`` (backend/api/routes/deal_workflow.py, same paths
  ``/deals/{deal_id}/workflow`` + ``/deals/{deal_id}/workflow/advance``).
POST /start is the only non-conflicting supported path.

Decision (2026-08-22): the rest of sprint5 (compliance / risk / regulation
routers) stays UNREGISTERED — sprint-era endpoints never validated against
production invariants.
"""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.routes.sprint5 import start_workflow

router = APIRouter(tags=["Deal Workflow"])

router.add_api_route(
    "/deals/{deal_id}/workflow/start",
    start_workflow,
    methods=["POST"],
    summary="Start a workflow for a deal (Sprint 5 supported path)",
)
