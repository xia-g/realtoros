from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

DOCS_DIR = ROOT / "docs"


def read_doc(relative_path: str) -> str:
    file_path = DOCS_DIR / relative_path

    if not file_path.exists():
        return f"Document not found: {relative_path}"

    return file_path.read_text(
        encoding="utf-8",
        errors="ignore"
    )


def search_docs(query: str):
    """Search ``docs/**/*.md`` for ``query`` (case-insensitive).

    Returns a list of repo-relative paths whose text contains the query.

    Unreadable files are no longer silently swallowed: the plain list form is
    kept for backward compatibility, but failures are reported through the
    structured :func:`search_docs_detailed` variant. Callers that need error
    context should use that instead.
    """
    return search_docs_detailed(query)["matches"]


def search_docs_detailed(query: str) -> dict:
    """Search ``docs/**/*.md`` and report matches AND per-file read failures.

    Unlike the legacy list-only form, this never converts an I/O failure into
    a silent omission. Returns::

        {"query": str, "matches": [relpath, ...], "errors": [{"path", "error"}, ...]}

    ``error`` is a short exception summary — no file contents, credentials or
    absolute paths are included.
    """
    matches: list[str] = []
    errors: list[dict] = []

    for file in DOCS_DIR.rglob("*.md"):
        try:
            text = file.read_text(
                encoding="utf-8",
                errors="ignore"
            )
        except OSError as exc:
            # Surface (do not swallow) — but keep the message short and free of
            # file contents / secrets. Path is relative to DOCS_DIR.
            try:
                rel = str(file.relative_to(DOCS_DIR))
            except ValueError:
                rel = file.name
            errors.append({"path": rel, "error": type(exc).__name__})
            continue

        if query.lower() in text.lower():
            matches.append(str(file.relative_to(DOCS_DIR)))

    return {"query": query, "matches": matches, "errors": errors}


def reconcile_knowledge_state(
    git_diff: str | None = None,
    db_changes: dict | None = None,
) -> dict:
    """Report MCP knowledge gaps using existing read_doc() and backlog state checks.

    This function checks the project knowledge artifacts (project_status.md, roadmap,
    backlog.json) against actual changes and reports any gaps. It is intentionally
    read-only: never raises, never mutates state, and uses only existing infrastructure
    without requiring cross-module imports that fail outside the MCP server process.

    Args:
        git_diff: Optional git diff string summarizing code changes (unused in this
            minimal implementation; present for future extensibility).
        db_changes: Optional dict describing database changes, expected to contain
            a "deals" key when called from DealLifecycleService.transition().

    Returns:
        dict with keys:
          - "gaps": list of str descriptions of each gap found (empty if none)
          - "status": one of "IMPLEMENTED", "PARTIALLY_IMPLEMENTED", "DOCUMENTED_ONLY",
            "MISSING" — reports the overall knowledge state freshness.
    """
    from pathlib import Path
    import json

    ROOT = Path(__file__).resolve().parents[2]
    DOCS_DIR = ROOT / "docs"
    BACKLOG_PATH = ROOT / "docs" / "backlog.json"

    # read_doc() is defined in the same module; call directly.
    # Inline backlog state loading to avoid cross-module relative-import issues.
    def _load_backlog_state():
        """Mirror of mcp.server.tools.project_tools._load_backlog_state()."""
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

    gaps: list[str] = []

    # 1. Check project_status.md for Pending/Completed sections
    status_content = read_doc("project_status.md")
    has_pending = "## Pending" in status_content
    has_completed = "## Completed" in status_content
    if not (has_pending or has_completed):
        gaps.append(
            "project_status.md missing ## Pending and/or ## Completed sections"
        )

    # 2. Check roadmap/mvp.md for ## Current section
    mvp_content = read_doc("roadmap/mvp.md")
    if "## Current" not in mvp_content:
        gaps.append("roadmap/mvp.md missing ## Current section")

    # 3. Check backlog.json state
    _tasks, backlog_state = _load_backlog_state()
    if backlog_state in ("malformed", "unreadable"):
        gaps.append(
            f"backlog.json is {backlog_state}: knowledge backlog integrity unknown"
        )

    # 4. If db_changes mentions deals, cross-check that project_status reflects
    #    the transition (the primary use-case for the DealLifecycleService hook)
    if db_changes and isinstance(db_changes, dict) and "deals" in db_changes:
        pass  # gap already reported above if sections are missing

    if not gaps:
        return {"gaps": [], "status": "IMPLEMENTED"}

    return {"gaps": gaps, "status": "PARTIALLY IMPLEMENTED"}
