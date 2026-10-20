from fastmcp import FastMCP

from .tools.project_tools import (
    get_vision,
    get_architecture,
    get_entities,
    get_roadmap,
    get_project_status,
    get_development_rules,
    get_all_skills,
    project_context as _project_context_impl,
    search_project_docs,
    search_project_memory as _search_project_memory,
    get_project_document as _get_project_document,
    domain_context as _domain_context,
    create_task as _create_task,
    list_tasks as _list_tasks,
    update_task as _update_task,
    update_project_status as _update_project_status,
    get_knowledge_revision,
)

from .tools.deal_tools import (
    check_deal_completeness as _check_deal_completeness,
    validate_document_package as _validate_document_package,
    get_regulation as _get_regulation,
    check_deal_status as _check_deal_status,
    check_deal_risks as _check_deal_risks,
    get_regulation_updates as _get_regulation_updates,
    get_next_actions as _get_next_actions,
)

from .tools import memory_tools

mcp = FastMCP(
    name="RealEstateOS"
)


@mcp.tool
def search_project(query: str):
    return search_project_docs(query)


@mcp.tool
def search_project_memory(
    query: str, limit: int = 10, offset: int = 0, kinds: object = None
):
    """Search project documents and implementation sources with provenance."""
    return _search_project_memory(query, limit=limit, offset=offset, kinds=kinds)


@mcp.tool
def get_project_document(path: str):
    """Return one allowlisted project document by relative path."""
    return _get_project_document(path)

@mcp.tool
def project_vision():
    return get_vision()


@mcp.tool
def project_architecture():
    return get_architecture()


@mcp.tool
def project_entities():
    return get_entities()


@mcp.tool
def project_roadmap():
    return get_roadmap()


@mcp.tool
def project_status():
    return get_project_status()


@mcp.tool
def development_rules():
    return get_development_rules()


@mcp.tool
def all_skills():
    return get_all_skills()


@mcp.tool
async def knowledge_revision(revision_id: str):
    """Retrieve a persisted knowledge revision by its revision ID.

    Args:
        revision_id: The unique identifier of the knowledge revision to retrieve.

    Returns:
        JSON string containing the revision data (revision_id, revision_number,
        source_document_id, created_at, metadata), or an error envelope if the
        revision is not found.

    Slice 4C-FIX (2026-10-16): the async tool function is AWAITED. The
    previous implementation returned the bare call — an unawaited coroutine —
    which the MCP protocol would serialize as a coroutine object instead of
    the revision payload.
    """
    return await get_knowledge_revision(revision_id)


@mcp.tool
def project_context():
    return _project_context_impl()


@mcp.tool
def domain_context(domain: str):
    """Load domain-specific documentation bundle.

    Args:
        domain: Domain name (e.g. 'accounting', 'crm', 'deal', 'knowledge', 'auth')
    """
    return _domain_context(domain)


# ─── Backlog tools ────────────────────────────────────────


@mcp.tool
def create_task(title: str, description: str = "", category: str = "general", priority: str = "medium"):
    """Create a new task in the technical backlog."""
    return _create_task(title, description, category, priority)


@mcp.tool
def list_tasks(status: str = "", category: str = ""):
    """List backlog tasks, optionally filtered by status or category."""
    return _list_tasks(status, category)


@mcp.tool
def update_task(task_id: str, status: str = ""):
    """Update a task's status (pending / in_progress / completed / cancelled)."""
    return _update_task(task_id, status)


# ─── Project status tools ─────────────────────────────────


@mcp.tool
def update_project_status(item: str, to_section: str):
    """Move an item from ## Pending to ## <to_section> → Completed."""
    return _update_project_status(item, to_section)


# ─── Deal Governance tools (P5.5) ─────────────────────────


@mcp.tool
def check_deal_completeness(deal_id: str, deal_type: str = "SALE_APARTMENT", completed_checkpoints: list[str] | None = None, uploaded_documents: list[str] | None = None):
    """Check a deal's compliance completeness and return a score (0-100)."""
    return _check_deal_completeness(deal_id, deal_type, completed_checkpoints, uploaded_documents)


@mcp.tool
def validate_document_package(deal_type: str, uploaded_documents: list[str]):
    """Validate which required documents are missing for a deal type."""
    return _validate_document_package(deal_type, uploaded_documents)


@mcp.tool
def get_regulation(query: str, min_trust: str = "COMMUNITY", limit: int = 5):
    """Search regulations by query, filtered by minimum trust level."""
    return _get_regulation(query, min_trust, limit)


# ─── Deal Copilot tools (Sprint 5) ────────────────────────


@mcp.tool
def check_deal_status(deal_id: str, deal_type: str = "SALE_APARTMENT"):
    """Check overall deal status including compliance score and risk assessment."""
    return _check_deal_status(deal_id, deal_type)


@mcp.tool
def check_deal_risks(deal_id: str):
    """Assess deal risks: ownership, minor owners, mortgage, restrictions."""
    return _check_deal_risks(deal_id)


@mcp.tool
def get_regulation_updates(source: str = "", since_days: int = 7):
    """Get recent regulation updates from Росреестр, ФНС, Минфин, etc."""
    return _get_regulation_updates(source, since_days)


@mcp.tool
def get_next_actions(deal_id: str, deal_type: str = "SALE_APARTMENT"):
    """Get recommended next actions for a deal based on compliance gaps and risks."""
    return _get_next_actions(deal_id, deal_type)




#
# A status describes WHAT IS KNOWN, not merely that a file exists. The scale is
# deliberately conservative:
#
#   PRESENT     — source/data was found; no claim about its truth is made.
#   DOCUMENTED  — a statement exists in a source (e.g. a roadmap/backlog entry);
#                 the source is not independently verified here.
#   IMPLEMENTED — supported by current implementation evidence (reserved; this
#                 module reads docs only and does not inspect code).
#   TESTED      — supported by IDENTIFIED test-EXECUTION evidence (reserved; a
#                 test file existing is NOT sufficient).
#   ACTIVATED   — supported by explicit activation/deployment evidence (reserved;
#                 a config flag being enabled is NOT sufficient).
#   BLOCKED     — an explicit prerequisite prevents progress.
#   CONFLICTING — sources disagree; both are retained.
#   SUPERSEDED  — the source/claim is known to be obsolete.
#   UNKNOWN     — evidence is insufficient to make any of the above claims.
#
# ``VERIFIED`` is only emitted when an exact claim, supporting evidence, a
# verification scope AND a real verification timestamp are available. This
# module never has a real verification timestamp for the docs it reads, so it
# never emits ``VERIFIED`` — the presence of data yields ``DOCUMENTED``/``PRESENT``.
_STATUS_SCALE = (
    "PRESENT",
    "DOCUMENTED",
    "IMPLEMENTED",
    "TESTED",
    "ACTIVATED",
    "BLOCKED",
    "CONFLICTING",
    "SUPERSEDED",
    "UNKNOWN",
    "VERIFIED",
)


def _evidence_status(has_data: bool, *, documented: bool = False) -> str:
    """Derive an honest status from the evidence actually available.

    This module reads project documents; it cannot independently verify them.
    Therefore:
      * no data                -> ``UNKNOWN``
      * data that only shows presence -> ``PRESENT``
      * data stating something -> ``DOCUMENTED`` (default for doc-derived claims)

    ``VERIFIED`` is intentionally never returned here — no verification
    timestamp/scope exists at this call site (P0-C.4.1).
    """
    if not has_data:
        return "UNKNOWN"
    return "DOCUMENTED" if documented else "PRESENT"


@mcp.tool
def get_current_phase():
    """Return the current development phase/sprint."""
    return memory_tools.get_current_phase()

@mcp.tool
def get_completed_work():
    """Return completed work items from roadmap, status, and backlog."""
    return memory_tools.get_completed_work()

@mcp.tool
def get_remaining_tasks():
    """Return outstanding tasks from the backlog (excluding completed/cancelled)."""
    return memory_tools.get_remaining_tasks()

@mcp.tool
def get_blocked_work():
    """Return blocked tasks and known implementation blockers."""
    return memory_tools.get_blocked_work()

@mcp.tool
def get_next_task():
    """Return the next recommended task from test/next-product-task.md."""
    return memory_tools.get_next_task()


if __name__ == "__main__":
    mcp.run()
