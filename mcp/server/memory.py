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
    *,
    docs_dir: str | Path | None = None,
) -> dict:
    """Check project-memory documents against the supported reconciliation contract.

    Read-only: never mutates files or DB. Returns ``{"status", "gaps"}``.

    Status precedence (highest first):
      ERROR                 — unreadable source, malformed JSON, invalid argument type
      MISSING               — required source file absent
      UNSUPPORTED_INPUT     — git_diff / non-empty db_changes supplied, but no
                              diff/db-to-knowledge reconciliation path exists
      PARTIALLY_IMPLEMENTED — sources readable but structurally incomplete
      IMPLEMENTED           — every supported check passed

    ``git_diff`` and non-empty ``db_changes`` are deliberately *not* treated as
    verified: no code maps them onto knowledge persistence, so they produce
    UNSUPPORTED_INPUT rather than a false IMPLEMENTED. Empty values are valid
    "no change" signals.

    A source that cannot be read never yields IMPLEMENTED; missing and error
    states are reported separately so callers can distinguish absence from
    failure. Staleness (document older than code) is NOT evaluated yet.
    """
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    docs = Path(docs_dir) if docs_dir is not None else root / "docs"
    backlog_path = docs / "backlog.json"

    gaps: list[str] = []
    severities: list[str] = []

    def add(level: str, message: str) -> None:
        gaps.append(message)
        severities.append(level)

    def read_source(name: str) -> str | None:
        path = docs / name
        if not path.exists():
            add("MISSING", f"{name}: missing")
            return None
        try:
            return path.read_text(encoding="utf-8")
        except OSError as exc:
            add("ERROR", f"{name}: unreadable ({type(exc).__name__})")
            return None

    if git_diff is not None and not isinstance(git_diff, str):
        add("ERROR", f"git_diff: invalid type {type(git_diff).__name__}")
        git_diff = None
    if db_changes is not None and not isinstance(db_changes, dict):
        add("ERROR", f"db_changes: invalid type {type(db_changes).__name__}")
        db_changes = None

    status_content = read_source("project_status.md")
    if status_content is not None:
        if "## Pending" not in status_content and "## Completed" not in status_content:
            add(
                "PARTIAL",
                "project_status.md: missing ## Pending and ## Completed sections",
            )

    mvp_content = read_source("roadmap/mvp.md")
    if mvp_content is not None and "## Current" not in mvp_content:
        add("PARTIAL", "roadmap/mvp.md: missing ## Current section")

    if not backlog_path.exists():
        add("MISSING", "backlog.json: missing")
    else:
        try:
            raw = backlog_path.read_text(encoding="utf-8")
        except OSError as exc:
            add("ERROR", f"backlog.json: unreadable ({type(exc).__name__})")
        else:
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                add("ERROR", "backlog.json: malformed JSON")
            else:
                if not isinstance(parsed, list):
                    add("ERROR", "backlog.json: expected a JSON array")

    if git_diff:
        add(
            "UNSUPPORTED_INPUT",
            "git_diff: supplied but diff-to-knowledge reconciliation is not implemented",
        )
    if db_changes:
        add(
            "UNSUPPORTED_INPUT",
            "db_changes: supplied but knowledge ingestion/persistence reconciliation is not implemented",
        )

    if "ERROR" in severities:
        status = "ERROR"
    elif "MISSING" in severities:
        status = "MISSING"
    elif "UNSUPPORTED_INPUT" in severities:
        status = "UNSUPPORTED_INPUT"
    elif "PARTIAL" in severities:
        status = "PARTIALLY_IMPLEMENTED"
    else:
        status = "IMPLEMENTED"

    return {"gaps": gaps, "status": status}
