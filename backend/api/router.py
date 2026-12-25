"""Main API router — aggregates all route modules."""
import logging
logger = logging.getLogger(__name__)

from fastapi import APIRouter

from backend.api.clients import router as clients_router
from backend.api.properties import router as properties_router
from backend.api.deals import router as deals_router
from backend.api.users import router as users_router
from backend.api.routes.leads import router as leads_router
from backend.api.routes.tasks import router as tasks_router
from backend.api.routes.documents import router as documents_router
from backend.api.routes.notifications import router as notifications_router
from backend.api.routes.system_jobs import router as system_jobs_router
from backend.api.routes.knowledge import router as knowledge_router
from backend.api.routes.knowledge_query import router as knowledge_query_router
from backend.api.routes.knowledge_explorer import router as explorer_router
from backend.api.routes.knowledge_sessions import router as sessions_router
from backend.api.routes.platform_settings import router as platform_router
from backend.api.routes.platform_llm import router as platform_llm_router
from backend.api.routes.auth import router as auth_router
from backend.api.routes.setup import router as setup_router
from backend.api.routes.companies import router as companies_router
from backend.api.routes.uploads import router as uploads_router
from backend.api.routes.ocr_lab import router as ocr_lab_router
from backend.api.routes.obligations import router as obligations_router
from backend.api.routes.processing import router as processing_router
from backend.api.routes.promote_to_deal import requirements_router, timeline_router
from backend.api.routes.deal_resolution import router as resolution_router
from backend.api.routes.admin_events import router as admin_events_router
from backend.accounting.api.routes import router as accounting_router
from backend.accounting.ledger.api.routes import router as ledger_router
from backend.accounting.tax.api.routes import router as tax_router
from backend.accounting.report.routes import router as report_router
from backend.api.routes.reports_canonical import router as reports_canonical_router
from backend.api.routes.tax_projection import router as tax_projection_router
from backend.accounting.reconciliation.routes import router as reconciliation_router
from backend.accounting.control.routes import router as control_router
from backend.api.routes.organizations_v2 import router as org_v2_router
from backend.api.routes.deal_workflow import router as deal_workflow_router
from backend.api.routes.deal_documents import router as deal_documents_router
from backend.api.routes.deals_v2 import router as deals_v2_router
from backend.api.routes.search import router as search_router
from backend.api.routes.sla import router as sla_router
from backend.api.routes.deal_workflow_start import router as deal_workflow_start_router
from backend.api.routes.posting import router as posting_router
from backend.api.routes.api_keys import router as api_keys_router
from backend.api.routes.dashboard import router as dashboard_router
from backend.api.routes.activity import router as activity_router

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(clients_router, prefix="/clients", tags=["Clients"])
api_router.include_router(properties_router, prefix="/properties", tags=["Properties"])
api_router.include_router(deals_router, prefix="/deals", tags=["Deals"])
# Canonical create only (app.deals); POST "" is the single production entry point.
api_router.include_router(deals_v2_router, tags=["Deals"])
# Production posting API (WO_POSTING_API_PRODUCTION): RFC 7807 + Idempotency-Key.
api_router.include_router(posting_router, tags=["Accounting"])
api_router.include_router(users_router, prefix="/users", tags=["Users"])
api_router.include_router(leads_router, prefix="/leads", tags=["Leads"])
api_router.include_router(tasks_router, prefix="/tasks", tags=["Tasks"])
api_router.include_router(documents_router, prefix="/documents", tags=["Documents"])
api_router.include_router(notifications_router, prefix="/notifications", tags=["Notifications"])
api_router.include_router(system_jobs_router, prefix="/jobs", tags=["System Jobs"])
api_router.include_router(knowledge_router, prefix="/knowledge", tags=["Knowledge"])
api_router.include_router(knowledge_query_router, prefix="", tags=["Knowledge"])
api_router.include_router(explorer_router, tags=["Knowledge Explorer"])
api_router.include_router(sessions_router, prefix="/agent/sessions", tags=["Knowledge Sessions"])
api_router.include_router(platform_router, prefix="/platform", tags=["Platform"])
api_router.include_router(platform_llm_router, prefix="/platform", tags=["Platform LLM"])
api_router.include_router(auth_router, prefix="/auth", tags=["Auth"])
# First-run wizard: public by design, refuses to run once the installation exists.
api_router.include_router(setup_router, prefix="/setup", tags=["Setup"])
api_router.include_router(companies_router, prefix="", tags=["Companies"])
api_router.include_router(uploads_router, prefix="", tags=["Uploads"])
# OCR sandbox: recognise a document with explicit OCR params and an optional
# LLM analysis, without an organization binding (writes nothing to the DB).
api_router.include_router(ocr_lab_router, prefix="", tags=["OCR Lab"])
api_router.include_router(obligations_router, prefix="", tags=["Obligations"])
api_router.include_router(processing_router, prefix="", tags=["Processing"])
# P0.6-M5: document→deal promote/bind are served by the canonical documents
# router above (app.documents). The legacy promote router is not mounted.
api_router.include_router(requirements_router, prefix="", tags=["Deal Requirements"])
api_router.include_router(timeline_router, prefix="", tags=["Deal Timeline"])
api_router.include_router(resolution_router, prefix="", tags=["Deal Resolution"])
api_router.include_router(accounting_router, prefix="", tags=["Accounting"])
api_router.include_router(ledger_router, prefix="", tags=["Ledger"])
api_router.include_router(tax_projection_router, prefix="", tags=["Reports"])
api_router.include_router(tax_router, prefix="", tags=["Tax"])
api_router.include_router(reports_canonical_router, prefix="", tags=["Reports"])
from backend.api.routes.operation_review import router as operation_review_router

api_router.include_router(operation_review_router, prefix="", tags=["Accounting Operations"])
from backend.api.routes.assistant import router as assistant_router

api_router.include_router(assistant_router, prefix="", tags=["Assistant"])
api_router.include_router(report_router, prefix="", tags=["Reports"])
api_router.include_router(reconciliation_router, prefix="", tags=["Reconciliation"])
api_router.include_router(control_router, prefix="", tags=["Control"])
api_router.include_router(admin_events_router, prefix="", tags=["Admin Events"])
api_router.include_router(org_v2_router, prefix="", tags=["Organizations"])
api_router.include_router(deal_workflow_router, prefix="", tags=["Deal Workflow"])
api_router.include_router(deal_documents_router, prefix="", tags=["Deal Documents"])
api_router.include_router(search_router, prefix="", tags=["Search"])
api_router.include_router(sla_router, prefix="", tags=["Deal SLA"])
api_router.include_router(deal_workflow_start_router, prefix="", tags=["Deal Workflow"])
api_router.include_router(dashboard_router, prefix="/dashboard", tags=["Dashboard"])
api_router.include_router(activity_router, prefix="/activity", tags=["Activity"])
api_router.include_router(api_keys_router, prefix="", tags=["API Keys"])

# ── MCP Router (JSON-RPC 2.0 implementation) ────────────────────────────────
from backend.api.routes.mcp import router as mcp_router

api_router.include_router(mcp_router, prefix="/mcp", tags=["MCP"])

# ── MCP legacy double-prefixed alias (R3 transition, 2026-10-12) ────────────
# The pre-R3 implementation self-prefixed the router with "/mcp" AND was
# included with prefix="/mcp", so production served /api/v1/mcp/mcp/* and the
# nginx boundary (api.spcnn.ru.conf location /api/v1/mcp/, path as-is) exposes
# exactly those paths to external clients. The canonical contract is now the
# single prefix above; this alias keeps the old double-prefixed paths alive
# for the transition period. LIMITED to the same 4 MCP endpoints (same router
# object, second mount — no new routes). Removal requires an operator decision
# to break the external double-prefixed contract.
from backend.api.routes.mcp import router as mcp_router_legacy_alias

api_router.include_router(mcp_router_legacy_alias, prefix="/mcp/mcp", tags=["MCP-legacy"])
# ── MCP Tools Bridge ────────────────────────────────────────────────────────
from backend.api.routes.mcp_tools_bridge import (
    register_mcp_tool,
    get_mcp_tool,
    get_all_mcp_tools,
)

# Initialize MCP tools on import
# This will import the tools from the MCP server and register them
# We do this here so tools are available when the router is imported
try:
    from backend.api.routes import mcp_tools_bridge
    logger.info("MCP tools bridge initialized")
except ImportError as e:
    logger.warning("Failed to initialize MCP tools bridge", error=str(e))
