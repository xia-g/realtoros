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
