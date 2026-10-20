"""Phase 4H S2/S3 — centralized MCP dispatch authorization policy.

Single source of truth for the HTTP MCP dispatch gate:

* **S2 (resource ownership).** Tenant-scoped tools must address a resource
  owned by the caller's active organization:
    - 4 deal tools -> ``deals.organization_id``;
    - ``knowledge_revision`` -> ``metadata->>'organization_id'`` and/or the
      owning ``public.document_intake.organization_id``. ``source_document_id``
      is not unique, so every matching intake row is resolved as a set and any
      disagreement / NULL / unparseable value fails closed.
* **S3 (per-tool authorization).** Mutating tools require an active
  organization membership whose ``role_code`` is exactly ``"admin"``.

Everything else is a global read and needs no tenant context.

Phase 4I adds two hardening rules:
- classification is fail closed — :func:`classify_tool_name` is the only way
  into dispatch, and a name outside all three sets is rejected with ``-32601``
  before any registry lookup or invocation;
- ambiguous ``document_intake`` ownership (several rows / NULL / unparseable)
  fails closed instead of trusting the first row.

Design constraints (Phase 4H):
- No tool signatures, registry, catalog, JSON-RPC envelope or stdio behavior
  is touched here — this module is consulted by the HTTP route only.
- Denials carry no IDs, params, metadata or exception text.
- The SQL adapter is read-only (SELECT only); ownership resolution for
  knowledge revisions lives in the pure helper ``resolve_revision_owner`` so
  it is unit-testable without a database.
"""

from __future__ import annotations

from typing import Final
from uuid import UUID

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.dependencies import TenantContext, get_session

# ── Tool classification (mirrors MCP server tool inventory) ──────────────────

#: Tools whose target resource must belong to the caller's organization.
#: 4 deal tools + knowledge_revision.
TENANT_SCOPED_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "check_deal_completeness",
        "check_deal_status",
        "check_deal_risks",
        "get_next_actions",
        "knowledge_revision",
    }
)

#: State-mutating tools. Over HTTP they require an active membership with the
#: admin role (S3). ``HTTP_BLOCKED_TOOLS`` is the S1 name, kept as an alias so
#: existing imports keep working.
MUTATING_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "create_task",
        "update_task",
        "update_project_status",
    }
)

HTTP_BLOCKED_TOOLS: Final[frozenset[str]] = MUTATING_TOOLS

#: Every remaining CALLABLE tool name. These are read-only and org-independent,
#: so they need no tenant context (except header validation when supplied).
#: Derived from the callable registry contract: MCP_TOOL_CATALOG minus the
#: unavailable canonical names minus TENANT_SCOPED_TOOLS minus MUTATING_TOOLS.
GLOBAL_READ_TOOLS: Final[frozenset[str]] = frozenset(
    {
        # Project read tools
        "get_vision",
        "get_architecture",
        "get_entities",
        "get_roadmap",
        "get_project_status",
        "get_development_rules",
        "get_all_skills",
        "project_context",
        "search_project_docs",
        "search_project_memory",
        "get_project_document",
        "domain_context",
        "list_tasks",
        # Deal read tools without a tenant-owned resource
        "validate_document_package",
        "get_regulation",
        "get_regulation_updates",
        # HTTP-surface aliases (canonicalized before the policy check)
        "project_vision",
        "project_architecture",
        "project_entities",
        "project_roadmap",
        # Project-memory tools (Phase 4N)
        "get_current_phase",
        "get_completed_work",
        "get_remaining_tasks",
        "get_blocked_work",
        "get_next_task",
        # Stdio-parity aliases (Phase 4N)
        "all_skills",
        "project_status",
        "development_rules",
        "search_project",
    }
)

#: HTTP alias -> canonical tool name. Aliases must never dodge the gate.
TOOL_ALIASES: Final[dict[str, str]] = {
    "project_vision": "get_vision",
    "project_architecture": "get_architecture",
    "project_entities": "get_entities",
    "project_roadmap": "get_roadmap",
    # Phase 4N: stdio-parity aliases.
    "all_skills": "get_all_skills",
    "project_status": "get_project_status",
    "development_rules": "get_development_rules",
    "search_project": "search_project_docs",
}

#: JSON-RPC error code for a resource that is absent OR owned by another org.
#: Deliberately indistinguishable: cross-tenant existence must not leak.
RESOURCE_NOT_FOUND_CODE: Final[int] = -32004

#: The only role allowed to invoke mutating tools over HTTP.
MUTATION_ROLE: Final[str] = "admin"


def canonical_tool_name(method: str) -> str:
    """Return the canonical name for an HTTP method (aliases resolved)."""
    return TOOL_ALIASES.get(method, method)


def role_allows_mutation(role_code: str) -> bool:
    """S3: only an exact ``admin`` role may invoke a mutating tool."""
    return role_code == MUTATION_ROLE


def classify_tool_name(name: str) -> str | None:
    """Fail-closed scope classification for a JSON-RPC method name.

    Returns ``"tenant"``, ``"mutating"`` or ``"global"`` for a known callable
    and ``None`` for anything else. Aliases are canonicalized first, so an
    alias can never be classified differently from its canonical tool.

    The module-level sets are looked up at call time (not captured), so a
    caller/test that rebinds them is honoured immediately.
    """
    canonical = canonical_tool_name(name)
    if canonical in TENANT_SCOPED_TOOLS:
        return "tenant"
    if canonical in MUTATING_TOOLS:
        return "mutating"
    if canonical in GLOBAL_READ_TOOLS:
        return "global"
    return None


# ── Knowledge-revision owner resolution (pure, DB-free) ─────────────────────


class _ConflictSentinel:
    """Marker for "candidates disagree" — ownership fails closed."""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - diagnostics only
        return "CONFLICT"


#: Returned by :func:`resolve_revision_owner` when the metadata org and the
#: source-document org disagree. Never a valid owner.
CONFLICT: Final = _ConflictSentinel()

RevisionOwner = UUID | None | _ConflictSentinel


def _parse_uuid(value: str | None) -> UUID | None:
    """Parse a UUID-ish value; missing/blank/invalid -> ``None``."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return UUID(raw)
    except (ValueError, TypeError, AttributeError):
        return None


def resolve_revision_owner(meta_org: str | None, doc_org: str | None) -> RevisionOwner:
    """Resolve a knowledge revision's owner from its two candidate columns.

    Rules (fail closed):
    - both candidates valid and equal   -> that owner;
    - both candidates valid and differ  -> ``CONFLICT``;
    - exactly one valid candidate       -> that owner;
    - neither valid/present             -> ``None``.

    A malformed candidate is treated as absent (``None``), never as an owner.
    """
    meta_uuid = _parse_uuid(meta_org)
    doc_uuid = _parse_uuid(doc_org)

    if meta_uuid is not None and doc_uuid is not None:
        if meta_uuid != doc_uuid:
            return CONFLICT
        return meta_uuid
    return meta_uuid if meta_uuid is not None else doc_uuid


def resolve_document_owner(values: list[str | None]) -> RevisionOwner:
    """Resolve the owner from *all* ``document_intake`` rows of a document.

    ``source_document_id`` is not guaranteed to be unique in
    ``public.document_intake``, so ownership must be resolved over the whole
    candidate set instead of trusting one arbitrary row:

    - no rows                                 -> ``None``;
    - exactly one row                         -> its UUID (invalid/blank -> ``None``);
    - several rows, any missing/invalid value -> ``CONFLICT``;
    - several rows with differing UUIDs       -> ``CONFLICT``;
    - several rows, all the same UUID         -> that UUID.

    Ambiguity always fails closed; a malformed value among several rows can
    never be silently dropped in favour of a well-formed sibling.
    """
    if not values:
        return None
    if len(values) == 1:
        return _parse_uuid(values[0])

    parsed = [_parse_uuid(value) for value in values]
    if any(owner is None for owner in parsed):
        return CONFLICT
    first = parsed[0]
    if any(owner != first for owner in parsed):
        return CONFLICT
    return first


# ── Policy interfaces ───────────────────────────────────────────────────────


class MCPPolicy:
    """Authorization policy port (overridable in tests)."""

    async def deal_owned_by(self, tenant: TenantContext, deal_id: str) -> bool:
        raise NotImplementedError

    async def revision_owned_by(self, tenant: TenantContext, revision_id: str) -> bool:
        raise NotImplementedError


class SqlMCPPolicy(MCPPolicy):
    """Read-only SQLAlchemy implementation (SELECT only, no writes)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def deal_owned_by(self, tenant: TenantContext, deal_id: str) -> bool:
        """True iff ``deals.id == deal_id`` is owned by the tenant org.

        Invalid/missing ID, absent row, NULL ``organization_id`` and
        cross-org rows are indistinguishable -> ``False``.
        """
        deal_uuid = _parse_uuid(deal_id)
        if deal_uuid is None:
            return False

        result = await self._session.execute(
            text("SELECT organization_id FROM deals WHERE id = :deal_id"),
            {"deal_id": deal_uuid},
        )
        row = result.first()
        if row is None:
            return False

        owner = _parse_uuid(row[0])
        return owner is not None and owner == tenant.organization_id

    async def revision_owned_by(self, tenant: TenantContext, revision_id: str) -> bool:
        """True iff the revision's resolved owner is the tenant org.

        Owner candidates: ``metadata->>'organization_id'`` and the org of
        ``public.document_intake`` for ``source_document_id``. ``source_document_id``
        is not unique, so ALL matching intake rows are resolved as a set
        (:func:`resolve_document_owner`); disagreement, NULL or an unparseable
        value among them fails closed. The resolved owner must also exist in
        ``compliance.organization_profiles`` (authoritative org registry).
        """
        if revision_id is None or str(revision_id).strip() == "":
            return False

        result = await self._session.execute(
            text(
                """
                SELECT metadata->>'organization_id' AS meta_org,
                       source_document_id
                FROM knowledge_revisions
                WHERE revision_id = :revision_id
                """
            ),
            {"revision_id": str(revision_id)},
        )
        row = result.first()
        if row is None:
            return False

        meta_org, source_document_id = row[0], row[1]

        doc_orgs: list[str | None] = []
        if source_document_id is not None and str(source_document_id).strip() != "":
            doc_result = await self._session.execute(
                text(
                    "SELECT organization_id FROM public.document_intake "
                    "WHERE document_id = :document_id"
                ),
                {"document_id": str(source_document_id)},
            )
            # ``source_document_id`` is not unique: resolve ownership over
            # EVERY matching intake row. Ambiguous candidates fail closed
            # instead of silently trusting whichever row came back first.
            doc_orgs = [
                None if doc_row[0] is None else str(doc_row[0])
                for doc_row in doc_result.all()
            ]

        doc_owner = resolve_document_owner(doc_orgs)
        if isinstance(doc_owner, _ConflictSentinel):
            return False
        doc_org = None if doc_owner is None else str(doc_owner)

        owner = resolve_revision_owner(
            None if meta_org is None else str(meta_org),
            doc_org,
        )
        if owner is None or isinstance(owner, _ConflictSentinel):
            return False

        # The owner must be a real organization profile, not a stray UUID in
        # revision metadata or an intake row.
        profile_result = await self._session.execute(
            text(
                "SELECT 1 FROM compliance.organization_profiles "
                "WHERE organization_id = :organization_id"
            ),
            {"organization_id": owner},
        )
        if profile_result.first() is None:
            return False

        return owner == tenant.organization_id


def get_mcp_policy(
    session: AsyncSession = Depends(get_session),
) -> MCPPolicy:
    """FastAPI dependency: policy bound to the request's async session."""
    return SqlMCPPolicy(session)


__all__ = [
    "TENANT_SCOPED_TOOLS",
    "MUTATING_TOOLS",
    "HTTP_BLOCKED_TOOLS",
    "GLOBAL_READ_TOOLS",
    "TOOL_ALIASES",
    "RESOURCE_NOT_FOUND_CODE",
    "MUTATION_ROLE",
    "CONFLICT",
    "MCPPolicy",
    "SqlMCPPolicy",
    "canonical_tool_name",
    "classify_tool_name",
    "role_allows_mutation",
    "resolve_revision_owner",
    "resolve_document_owner",
    "get_mcp_policy",
]
