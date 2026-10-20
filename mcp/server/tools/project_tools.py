import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..memory import read_doc
from ..memory import search_docs_detailed
from ..memory_index import get_index
from ..source_index import get_source_index
from ..reachability import router_reachability_summary as _router_reachability_summary
from ..test_evidence import test_evidence_summary as _test_evidence_summary

ROOT = Path(__file__).resolve().parents[3]
BACKLOG_PATH = ROOT / "docs" / "backlog.json"
STATUS_PATH = ROOT / "docs" / "project_status.md"


class BacklogError(Exception):
    """Raised when the backlog cannot be loaded into a known-good state.

    Distinguishes malformed JSON / unreadable-file from a legitimately missing
    or valid-empty backlog, so callers never treat a corrupt file as empty.
    """


def _load_backlog_state() -> tuple[list[dict], str]:
    """Load the backlog and report which state it was found in.

    Returns ``(tasks, state)`` where ``state`` is one of:

      * ``"missing"``   — file does not exist (caller may treat as empty)
      * ``"empty"``     — file exists and holds a valid empty array ``[]``
      * ``"populated"`` — file exists and holds a valid non-empty array
      * ``"malformed"`` — file exists but is not valid JSON, or is not an array
      * ``"unreadable"``— file exists but could not be read (I/O error)

    ``tasks`` is ``[]`` for every non-populated state. Malformed/unreadable
    states RAISE nothing here; callers decide whether to proceed (read-only)
    or refuse (mutating).
    """
    if not BACKLOG_PATH.exists():
        return [], "missing"
    try:
        raw = BACKLOG_PATH.read_text(encoding="utf-8")
    except OSError:
        return [], "unreadable"
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return [], "malformed"
    if not isinstance(parsed, list):
        return [], "malformed"
    if not parsed:
        return [], "empty"
    return parsed, "populated"


def _load_backlog() -> list[dict]:
    """Backward-compatible list loader.

    Returns the task list for ``missing``/``empty``/``populated`` states, and
    raises :class:`BacklogError` for ``malformed``/``unreadable`` so a corrupt
    file is never silently treated as an empty backlog.
    """
    tasks, state = _load_backlog_state()
    if state in ("malformed", "unreadable"):
        raise BacklogError(f"backlog.json is {state}")
    return tasks


def _backlog_error_json(state: str) -> str:
    """Structured error envelope for a non-loadable backlog."""
    return json.dumps(
        {
            "error": f"backlog.json is {state}",
            "state": state,
        },
        ensure_ascii=False,
    )



def _save_backlog(tasks: list[dict]) -> None:
    BACKLOG_PATH.write_text(
        json.dumps(tasks, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


# ─── Backlog: create / list / update ───────────────────────────────


def create_task(
    title: str,
    description: str = "",
    category: str = "general",
    priority: str = "medium",
) -> str:
    tasks, state = _load_backlog_state()
    if state in ("malformed", "unreadable"):
        # Refuse to write: appending would silently overwrite a corrupt file.
        return _backlog_error_json(state)
    now = datetime.now(timezone.utc).isoformat()
    task = {
        "id": str(uuid.uuid4()),
        "title": title,
        "description": description,
        "status": "pending",
        "category": category,
        "priority": priority,
        "created_at": now,
        "updated_at": now,
    }
    tasks.append(task)
    _save_backlog(tasks)
    return json.dumps(task, ensure_ascii=False, indent=2)


def list_tasks(status: str = "", category: str = "") -> str:
    tasks, state = _load_backlog_state()
    if state in ("malformed", "unreadable"):
        return _backlog_error_json(state)
    if status:
        tasks = [t for t in tasks if t["status"] == status]
    if category:
        tasks = [t for t in tasks if t["category"] == category]
    if not tasks:
        return "[]"
    return json.dumps(tasks, ensure_ascii=False, indent=2)


def update_task(task_id: str, status: str = "") -> str:
    tasks, state = _load_backlog_state()
    if state in ("malformed", "unreadable"):
        # Refuse to write: rewriting would silently destroy a corrupt file.
        return _backlog_error_json(state)
    for t in tasks:
        if t["id"] == task_id:
            if status:
                t["status"] = status
            t["updated_at"] = datetime.now(timezone.utc).isoformat()
            _save_backlog(tasks)
            return json.dumps(t, ensure_ascii=False, indent=2)
    return json.dumps({"error": f"Task {task_id} not found"})


# ─── Project status: move items from Pending → Completed ───────────


def update_project_status(item: str, to_section: str) -> str:
    """Move an item from ## Pending to ## <to_section> → Completed.

    Args:
        item: The exact item name (e.g. 'ER Model')
        to_section: Target section header (e.g. 'Documentation', 'Infrastructure')
    """
    if not STATUS_PATH.exists():
        return json.dumps({"error": "project_status.md not found"})

    text = STATUS_PATH.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)

    # ── 1. Find and remove item from Pending section ──
    in_pending = False
    pending_found = False
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## Pending"):
            in_pending = True
            new_lines.append(line)
            continue
        if in_pending and stripped.startswith("## "):
            # Reached next section — Pending section ended
            in_pending = False
            new_lines.append(line)
            continue
        if in_pending and stripped == f"- {item}":
            pending_found = True
            continue  # skip — remove from Pending
        new_lines.append(line)

    if not pending_found:
        return json.dumps({"error": f"'{item}' not found in ## Pending"})

    # ── 2. Find target section and insert item under Completed ──
    target_header = f"## {to_section}"
    in_target = False
    after_completed = False
    result_lines: list[str] = []
    inserted = False

    for line in new_lines:
        stripped = line.strip()
        if stripped.startswith(target_header):
            in_target = True
            after_completed = False
            result_lines.append(line)
            continue
        if in_target and stripped.startswith("## "):
            # Reached next section — insert before if not yet done
            if not inserted:
                result_lines.append(f"- {item}\n")
                inserted = True
            in_target = False
            after_completed = False
            result_lines.append(line)
            continue
        if in_target and stripped == "Completed:":
            after_completed = True
            result_lines.append(line)
            continue
        if in_target and after_completed:
            if stripped.startswith("- ") and stripped[2:].strip().lower() > item.lower():
                # Insert in alphabetical order
                if not inserted:
                    result_lines.append(f"- {item}\n")
                    inserted = True
                result_lines.append(line)
                continue
            elif stripped.startswith("- "):
                result_lines.append(line)
                continue
            else:
                # End of Completed list — insert if not yet done
                if not inserted:
                    result_lines.append(f"- {item}\n")
                    inserted = True
                result_lines.append(line)
                continue
        result_lines.append(line)

    # If target section never appeared
    if not inserted:
        return json.dumps({"error": f"Section '## {to_section}' not found"})

    STATUS_PATH.write_text("".join(result_lines), encoding="utf-8")
    return json.dumps(
        {"success": True, "item": item, "moved_to": f"{to_section} → Completed"},
        ensure_ascii=False,
        indent=2,
    )


# ─── Existing read helpers ─────────────────────────────────────────


def search_project_docs(query: str):
    """Structured search: returns matches AND per-file read failures.

    Returns ``{"query", "matches", "errors"}`` so an unreadable file surfaces
    as an explicit error entry instead of being silently dropped. ``errors`` is
    empty on a fully clean search.
    """
    return search_docs_detailed(query)


_ALLOWED_KINDS = ("doc", "code", "migration", "test", "config")


def _normalize_kinds(kinds: object) -> list[str] | None:
    """Return canonical requested kinds, or None for invalid input."""
    if kinds is None:
        return ["doc"]
    if isinstance(kinds, str):
        parts = [part.strip() for part in kinds.split(",") if part.strip()]
    elif isinstance(kinds, (list, tuple)):
        if not all(isinstance(part, str) for part in kinds):
            return None
        parts = [part.strip() for part in kinds if part.strip()]
    else:
        return None
    if not parts or any(part not in _ALLOWED_KINDS for part in parts):
        return None
    requested = set(parts)
    return [kind for kind in _ALLOWED_KINDS if kind in requested]


def _index_summary(name: str, status: dict[str, object] | None, error: str | None = None) -> dict[str, object]:
    if error:
        return {"name": name, "available": False, "error": error}
    return {
        "name": name,
        "available": True,
        "freshness": (status or {}).get("freshness"),
        "docs_freshness": (status or {}).get("docs_freshness"),
        "code_freshness": (status or {}).get("code_freshness"),
        "worktree_state": (status or {}).get("worktree_state"),
        "verified_against_sources": (status or {}).get("verified_against_sources"),
        "dirty_sources": (status or {}).get("dirty_sources"),
        "untracked_sources": (status or {}).get("untracked_sources"),
    }


def _merged_result(
    query: str,
    *,
    docs_result: dict | None,
    source_result: dict | None,
    limit: int,
    offset: int,
    truncated: bool = False,
) -> dict:
    merged: list[dict] = []
    for item in (docs_result or {}).get("items", []):
        item = dict(item)
        item.setdefault("kind", "doc")
        item.setdefault("line_start", item.get("line"))
        item.setdefault("line_end", item.get("line"))
        item.setdefault("symbol", None)
        item["index"] = "docs"
        merged.append(item)
    for item in (source_result or {}).get("items", []):
        item = dict(item)
        item.setdefault("line_start", item.get("symbol_line_start", item.get("line")))
        item.setdefault("line_end", item.get("symbol_line_end", item.get("line")))
        item.setdefault("heading", None)
        item.setdefault("source_status", "INDEXED")
        item["index"] = "source"
        merged.append(item)

    deduped: dict[tuple, dict] = {}
    for item in merged:
        key = (
            item.get("path"),
            item.get("kind"),
            item.get("line"),
            item.get("symbol") or item.get("heading"),
        )
        existing = deduped.get(key)
        if existing is None or item.get("score", 0) > existing.get("score", 0):
            deduped[key] = item
    ranked = sorted(
        deduped.values(),
        key=lambda item: (
            -int(item.get("score", 0)),
            str(item.get("path", "")),
            int(item.get("line", 0)),
            str(item.get("kind", "")),
        ),
    )
    return {
        "query": query,
        "total": len(ranked),
        "limit": limit,
        "offset": offset,
        "items": ranked[offset : offset + limit],
        "truncated": truncated,
    }


def search_project_memory(
    query: str,
    limit: int = 10,
    offset: int = 0,
    kinds: object = None,
) -> str:
    """Search project docs and implementation sources with evidence provenance.

    Defaults to documentation only (``kinds=["doc"]``).  Explicit ``kinds``
    accepts ``doc``, ``code``, ``migration``, ``test`` and ``config``.
    """
    def _error(code: str, message: str) -> str:
        return json.dumps(
            {"error": {"code": code, "message": message}}, ensure_ascii=False
        )

    if not isinstance(query, str) or not query.strip():
        return _error("INVALID_PARAMS", "query must be a non-empty string")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        return _error("INVALID_PARAMS", "limit must be an integer in 1..100")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        return _error("INVALID_PARAMS", "offset must be a non-negative integer")
    requested = _normalize_kinds(kinds)
    if requested is None:
        return _error(
            "INVALID_PARAMS",
            "kinds must be a non-empty subset of doc, code, migration, test, config",
        )

    wants_docs = "doc" in requested
    wants_source = any(kind != "doc" for kind in requested)
    source_kinds = tuple(kind for kind in requested if kind != "doc")
    docs_index = docs_result = docs_status = docs_error = None
    source_index = source_result = source_status = source_error = None
    truncated = False

    if wants_docs:
        try:
            # Search is read-only: never persist a rebuilt document index.
            docs_index = get_index(persist=False)
            docs_status = docs_index.status()
            if len(requested) == 1:
                docs_result = docs_index.search(query, limit=limit, offset=offset)
            else:
                docs_result = docs_index.search(query, limit=100, offset=0)
                truncated = truncated or docs_result.get("total", 0) > 100
        except Exception as exc:
            docs_error = f"{type(exc).__name__}: {exc}"
            if not wants_source:
                return _error("INDEX_UNAVAILABLE", docs_error)

    if wants_source:
        try:
            source_index = get_source_index(ROOT, persist=False)
            source_status = source_index.status()
            source_result = source_index.search(
                query,
                limit=100 if wants_docs else limit,
                offset=0 if wants_docs else offset,
                kinds=source_kinds,
            )
            if wants_docs:
                truncated = truncated or source_result.get("total", 0) > 100
        except Exception as exc:
            source_error = f"{type(exc).__name__}: {exc}"
            if not wants_docs:
                return _error("SOURCE_INDEX_UNAVAILABLE", source_error)

    if wants_docs and not wants_source:
        result = dict(docs_result or {})
        result["items"] = [
            {
                **item,
                "kind": "doc",
                "line_start": item.get("line"),
                "line_end": item.get("line"),
                "symbol": None,
                "index": "docs",
            }
            for item in result.get("items", [])
        ]
        result["index"] = docs_status
        result["source_scope"] = "ALLOWLISTED_DOCS"
    elif wants_source and not wants_docs:
        result = dict(source_result or {})
        result["items"] = [
            {
                **item,
                "line_start": item.get("symbol_line_start", item.get("line")),
                "line_end": item.get("symbol_line_end", item.get("line")),
                "heading": None,
                "source_status": "INDEXED",
                "index": "source",
            }
            for item in result.get("items", [])
        ]
        result["source_scope"] = "ALLOWLISTED_SOURCE"
    else:
        # Mixed mode: merge the bounded top results from each independent index.
        merged = _merged_result(
            query,
            docs_result=docs_result,
            source_result=source_result,
            limit=limit,
            offset=offset,
            truncated=truncated,
        )
        result = merged
        result["source_scope"] = "ALLOWLISTED_DOCS+SOURCE"

    if wants_docs:
        result["index"] = docs_status
    result["indices"] = {
        "docs": _index_summary("docs", docs_status, docs_error) if wants_docs else None,
        "source": _index_summary("source", source_status, source_error) if wants_source else None,
    }
    errors = [error for error in (docs_error, source_error) if error]
    result["partial"] = bool(errors)
    result["index_status"] = "PARTIAL" if errors else "COMPLETE"
    result["freshness"] = {
        "docs": (docs_status or {}).get("freshness") if wants_docs else None,
        "source": (source_status or {}).get("freshness") if wants_source else None,
    }
    # Reader contract (Stage C): where the answer came from and whether the
    # snapshot behind it is current.  Additive fields; no behaviour change.
    result["index_origin"] = {
        "docs": (docs_status or {}).get("origin") if wants_docs else None,
        "source": (source_status or {}).get("origin") if wants_source else None,
    }
    result["snapshot_state"] = {
        "docs": (docs_status or {}).get("snapshot_state") if wants_docs else None,
        "source": (source_status or {}).get("snapshot_state") if wants_source else None,
    }
    result["index_built_at"] = {
        "docs": (docs_status or {}).get("built_at") if wants_docs else None,
        "source": (source_status or {}).get("built_at") if wants_source else None,
    }
    return json.dumps(result, ensure_ascii=False, indent=2)


def get_project_document(path: str) -> str:
    """Return one allowlisted document by relative path, with provenance."""
    def _error(code: str, message: str) -> str:
        return json.dumps(
            {"error": {"code": code, "message": message}}, ensure_ascii=False
        )

    if not isinstance(path, str) or not path.strip():
        return _error("INVALID_PARAMS", "path must be a non-empty string")
    try:
        # Document retrieval is read-only: never persist a rebuilt index.
        index = get_index(persist=False)
        doc = index.get_document(path)
    except ValueError as exc:
        message = str(exc)
        code = (
            "STALE_CONTENT"
            if "content changed" in message or "unavailable" in message
            else "PATH_NOT_ALLOWED"
        )
        return _error(code, message)
    except KeyError as exc:
        return _error("NOT_FOUND", str(exc))
    except Exception as exc:
        return _error("INDEX_UNAVAILABLE", f"{type(exc).__name__}: {exc}")

    result = dict(doc)
    result["source_status"] = "INDEXED"
    result["evidence_level"] = "DOCUMENT_ONLY"
    status = index.status()
    result["index"] = status
    # Reader contract (Stage C): never present a memory build as a verified snapshot.
    result["index_origin"] = status.get("origin")
    result["snapshot_state"] = status.get("snapshot_state")
    result["index_built_at"] = status.get("built_at")
    return json.dumps(result, ensure_ascii=False)


def get_vision():
    return read_doc("vision/project_vision.md")


def get_architecture():
    return read_doc("architecture/system_architecture.md")


def get_entities():
    return read_doc("domain/entities.md")


def get_roadmap():
    return read_doc("roadmap/mvp.md")


def domain_context(domain: str) -> str:
    """Load domain-specific documentation bundle.

    Args:
        domain: A documentation domain under ``docs/`` (e.g. 'accounting',
            'crm'). Any domain directory that exists under ``docs/`` is
            discoverable; domains with no documentation return an explicit
            unknown-domain error.

    Returns:
        JSON dict of all relevant docs for the domain.
    """
    import json
    from ..memory import read_doc
    from ..memory import DOCS_DIR

    # Explicit ordering for domains with a curated doc set. Any domain not
    # listed here is discovered from its directory on disk (see below).
    DOMAIN_MAP = {
        "accounting": [
            "accounting/architecture.md",
            "accounting/freeze.md",
            "accounting/roadmap.md",
            "accounting/ledger_boundary.md",
            "accounting/posting_model.md",
            "accounting/phase3_freeze.md",
            "accounting/phase3_acceptance.md",
            "accounting/tax_boundary.md",
            "accounting/tax_assignment_model.md",
            "accounting/tax_register_model.md",
            "accounting/phase4_freeze.md",
            "accounting/phase4_acceptance.md",
            "accounting/chart_of_accounts.md",
            "accounting/reporting_boundary.md",
            "accounting/report_ai_boundary.md",
            "accounting/phase4_consolidated_report.md",
            "accounting/RC1-declaration.md",
            "accounting/integration/bank_import.md",
            "accounting/integration/document_intake.md",
            "accounting/integration/ocr.md",
            "accounting/integration/final_report.md",
            "accounting/validation/environment.md",
            "accounting/validation/smoke.md",
            "accounting/validation/e2e.md",
            "accounting/validation/failure.md",
            "accounting/validation/explainability.md",
            "accounting/validation/performance.md",
            "accounting/validation/final_report.md",
            "accounting/backlog/reconciliation_perf.md",
            "adr/ADR-013-ledger-boundary.md",
            "adr/ADR-014-tax-assignment-layer.md",
            "adr/ADR-015-report-is-generated-artifact.md",
        ],
    }

    files = list(DOMAIN_MAP.get(domain, []))

    # Directory-driven discovery: if the domain has its own docs directory,
    # include any top-level .md files that are not already curated above.
    # This is what makes 'crm' (and any future documented domain) resolvable
    # without a hand-maintained allowlist.
    domain_dir = DOCS_DIR / domain
    if domain_dir.is_dir():
        for f in sorted(domain_dir.glob("*.md")):
            rel = str(f.relative_to(DOCS_DIR))
            if rel not in files:
                files.append(rel)

    if not files:
        return json.dumps({"error": f"Unknown domain: {domain}"})

    # Add testing docs if they exist
    testing_dir = DOCS_DIR / domain / "testing"
    if testing_dir.exists():
        for f in sorted(testing_dir.glob("*.md")):
            rel = str(f.relative_to(DOCS_DIR))
            if rel not in files:
                files.append(rel)

    # Auto-scan integration/, validation/, backlog/, runbooks/ subdirs
    for sub in ["integration", "validation", "backlog", "runbooks"]:
        sub_dir = DOCS_DIR / domain / sub
        if sub_dir.exists():
            for f in sorted(sub_dir.glob("*.md")):
                rel = str(f.relative_to(DOCS_DIR))
                if rel not in files:
                    files.append(rel)

    result = {}
    for f in files:
        content = read_doc(f)
        if not content.startswith("Document not found"):
            result[f] = content
    if not result:
        return json.dumps({"error": f"No docs found for domain: {domain}"})
    return json.dumps(result, ensure_ascii=False, indent=2)


def get_project_status():
    return read_doc("project_status.md")


def get_development_rules():
    return read_doc("development_rules.md")


def get_all_skills():
    ROOT = Path(__file__).resolve().parents[3]
    skills_dir = ROOT / "docs" / "skills"
    result = {}
    if skills_dir.exists():
        for f in sorted(skills_dir.glob("*.md")):
            result[f.stem] = f.read_text(encoding="utf-8", errors="ignore")
    return json.dumps(result, ensure_ascii=False)


async def _get_revision_by_id(revision_id: str) -> dict | None:
    """Internal async function to fetch a revision from the database."""
    from backend.database import async_session_factory
    from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import PostgreSQLKnowledgeRevisionRepository, _knowledge_revisions
    
    async with async_session_factory() as session:
        repo = PostgreSQLKnowledgeRevisionRepository(session=session)
        record = await repo.get_by_id(revision_id)
        if record is None:
            return None
        
        # Serialize to JSON-compatible dict
        result = {
            "revision_id": record.revision_id,
            "revision_number": record.revision_number,
            "source_document_id": record.source_document_id,
            "created_at": record.created_at.isoformat() if record.created_at else None,
            "metadata": dict(record.metadata or {}),
        }
        
        # Include JSON snapshot fields if present
        if record.revision_id:  # placeholder - we don't have snapshot in KnowledgeRevisionRecord
            pass
        
        return result


async def get_knowledge_revision(revision_id: str) -> str:
    """Retrieve a persisted knowledge revision by ID.

    Args:
        revision_id: The unique identifier of the knowledge revision to retrieve.

    Returns:
        JSON string containing the revision data, or an error envelope if not found.
    """
    import asyncio
    import json

    async def _inner():
        from backend.database import async_session_factory
        from backend.infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import PostgreSQLKnowledgeRevisionRepository, _knowledge_revisions
        
        async with async_session_factory() as session:
            repo = PostgreSQLKnowledgeRevisionRepository(session=session)
            record = await repo.get_by_id(revision_id)
            if record is None:
                return None
            
            # Serialize to JSON-compatible dict
            return {
                "revision_id": record.revision_id,
                "revision_number": record.revision_number,
                "source_document_id": record.source_document_id,
                "created_at": record.created_at.isoformat() if record.created_at else None,
                "metadata": dict(record.metadata or {}),
            }

    # The MCP runtime will properly await this coroutine when the tool
    # is invoked through the protocol. No asyncio.run() needed — we're
    # already in an async context.
    result = await _inner()
    if result is None:
        return json.dumps({
            "error": f"Knowledge revision '{revision_id}' not found",
            "revision_id": revision_id,
        }, ensure_ascii=False, indent=2)
    return json.dumps(result, ensure_ascii=False, indent=2)
def project_knowledge_gaps():
    """Return knowledge gaps and staleness indicators."""
    from mcp.server.tools.project_tools import project_context, _test_evidence_summary, _router_reachability_summary
    import json
    
    ctx = project_context()
    te = _test_evidence_summary()
    reach = _router_reachability_summary()
    
    gaps = {}
    # Check test evidence staleness
    if te["state"] == "UNKNOWN" and len(te.get("evidence", [])) > 0:
        gaps["test_evidence_stale"] = True
    else:
        gaps["test_evidence_stale"] = False
    
    # Check roadmap currency
    roadmap = ctx.get("roadmap", "")
    gaps["roadmap_current_section"] = "## Current" in roadmap
    
    # Check reachability
    gaps["reachability_state"] = reach["state"]
    gaps["reachability_counts"] = reach["counts"]
    
    return gaps

def project_context():
    ctx = {
        "vision": get_vision(),
        "architecture": get_architecture(),
        "entities": get_entities(),
        "roadmap": get_roadmap(),
        "status": get_project_status(),
        "rules": get_development_rules(),
        "skills": get_all_skills(),
        # Additive (P0-C.2 slice 2): static router reachability. Explains which
        # APIRouter modules the registration chain statically includes — and
        # which exist only as implementation. Adds a key; removes/renames none.
        "reachability": _router_reachability_summary(),
        # Additive (P0-C.2 slice 3): test-execution evidence. Independent of
        # reachability; UNKNOWN unless a trustworthy JUnit artifact exists.
        "test_evidence": _test_evidence_summary(),
    }
    return json.dumps(ctx, ensure_ascii=False)
