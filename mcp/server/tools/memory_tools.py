"""FastMCP-free project-memory tools.

Extracted verbatim from ``mcp/server/main.py`` (Phase 4N) so the HTTP bridge can
import the five memory-tool implementations WITHOUT importing FastMCP. The
stdio server (``mcp/server/main.py``) keeps thin ``@mcp.tool`` wrappers that
delegate here, so HTTP and stdio share one implementation.

stdlib only: no FastMCP, no backend imports.
"""

from __future__ import annotations

import json
from pathlib import Path

# Get the root directory of the project (three levels up from this file:
# tools/ -> server/ -> mcp/ -> repo root).
ROOT = Path(__file__).resolve().parents[3]

# Paths to source files
MVP_PATH = ROOT / "docs" / "roadmap" / "mvp.md"
STATUS_PATH = ROOT / "docs" / "project_status.md"
BACKLOG_PATH = ROOT / "docs" / "backlog.json"
NEXT_TASK_PATH = ROOT / "test" / "next-product-task.md"


# Helper to read files safely
def _read_file_safe(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _display_path(path: Path) -> str:
    """Best-effort repo-relative path; falls back to the absolute path.

    ``Path.relative_to`` raises ValueError when ``path`` is not under ROOT
    (e.g. a redirected/overridden location). Report the path honestly instead
    of crashing the tool.
    """
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)

def _read_json_safe(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return [], "file not found"
    except json.JSONDecodeError as e:
        return [], f"invalid JSON: {e}"
    except OSError as e:
        return [], f"OS error: {e}"

def _extract_completed_from_status(status_content: str) -> list:
    """Extract list items from sections whose header contains 'Completed'."""
    completed = []
    in_completed = False
    for line in status_content.splitlines():
        stripped = line.strip()
        if stripped.startswith('#'):
            # Header line: check if it denotes a completed section
            if 'Completed' in stripped:
                in_completed = True
            else:
                in_completed = False
            continue
        if in_completed and stripped.startswith('- '):
            completed.append(stripped[2:].strip())
    return completed

def _extract_current_phase(mvp_content: str) -> str:
    """Extract the first non-empty line under the '## Current' section."""
    lines = mvp_content.splitlines()
    in_current = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## Current"):
            in_current = True
            continue
        if in_current:
            if stripped.startswith("## "):
                break
            if stripped:
                return stripped
    return "UNKNOWN"

def _extract_completed_from_mvp(mvp_content: str) -> list:
    """Extract sprint headings and bullet items from the '## Completed' section."""
    completed = []
    in_completed = False
    for line in mvp_content.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            if "Completed" in stripped:
                in_completed = True
            else:
                in_completed = False
            continue
        if in_completed:
            if stripped.startswith("### Sprint") or stripped.startswith("- "):
                completed.append(stripped)
    return completed


def _parse_task_sections(content: str) -> dict:
    """Parse 'Section:' blocks with '- ' bullets from the next-task file.

    The canonical ``test/next-product-task.md`` uses a simple flat format::

        Task: <one-line title>
        Current status: <one-line status>
        Dependencies:
          - item
          - item
        Acceptance criteria:
          - item
        Why this is next: <one-line reason>

    Returns a dict of ``{section_label: [bullet, ...]}`` for sections that carry
    a bullet list (``Dependencies``, ``Acceptance criteria``). A section with no
    bullets yields an empty list. Sections absent from the file are omitted
    entirely (absent != empty) so callers can distinguish "not declared" from
    "declared empty". Section labels are matched case-insensitively and by the
    part before the first ':'.
    """
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("- ") or stripped.startswith("* "):
            if current is not None:
                sections.setdefault(current, []).append(stripped[2:].strip())
            continue
        if ":" in stripped and not line.startswith((" ", "\t")):
            label = stripped.split(":", 1)[0].strip().lower()
            current = label
            sections.setdefault(current, [])
    return sections


def _read_scalar_field(content: str, field: str) -> str | None:
    """Return the inline value of a ``Field: value`` line, or None if absent.

    Only matches top-level (non-indented) lines. Used for one-line fields such
    as 'Task:', 'Current status:' and 'Why this is next:'.
    """
    prefix = field.lower() + ":"
    for line in content.splitlines():
        if line.startswith((" ", "\t")):
            continue
        stripped = line.strip()
        if stripped.lower().startswith(prefix):
            value = stripped[len(field) + 1:].strip()
            return value or None
    return None


# --- Freshness semantics (P0-B.2) -----------------------------------------
#
# A tool's freshness is derived from the mtime of the evidence files it actually
# read — NOT from the wall clock at call time. mtime is only a proxy for "when
# the source last changed"; it does NOT assert the content is semantically
# correct or was validated then. The metadata is therefore named
# ``source_modified_at`` (not ``last_verified``), and ``last_verified`` is kept
# for envelope compatibility but set to ``None`` so it no longer makes a false
# "verified today" claim.
#
# Conservative staleness threshold: evidence older than this is reported as
# STALE. Chosen conservatively (14 days) so short-lived docs surface quickly
# rather than being silently treated as current.
_FRESHNESS_STALE_AFTER_DAYS = 14


def _source_timestamp(path: Path) -> dict:
    """Return source-availability + mtime metadata for one evidence file.

    ``state`` is one of:
      * ``AVAILABLE``  — file exists and its mtime was read
      * ``MISSING``    — file does not exist
      * ``UNKNOWN``    — exists but mtime is unreliable/unreadable

    ``modified_at`` is a timezone-aware ISO-8601 string when known, else None.
    """
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {"path": _display_path(path), "state": "MISSING", "modified_at": None}
    except OSError:
        return {"path": _display_path(path), "state": "UNKNOWN", "modified_at": None}

    mtime = getattr(stat, "st_mtime", None)
    if not mtime:
        return {"path": _display_path(path), "state": "UNKNOWN", "modified_at": None}

    from datetime import datetime, timezone

    try:
        dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return {"path": _display_path(path), "state": "UNKNOWN", "modified_at": None}

    age_days = (datetime.now(tz=timezone.utc) - dt).total_seconds() / 86400.0
    return {
        "path": _display_path(path),
        "state": "AVAILABLE",
        "modified_at": dt.isoformat(),
        "age_days": round(age_days, 1),
    }


def _freshness(*paths: Path) -> dict:
    """Aggregate freshness across the evidence files a tool actually read.

    Aggregation rule: report the OLDEST contributing source as the aggregate
    ``source_modified_at`` (conservative — a result is only as fresh as its
    stalest input), with per-source detail retained. ``freshness`` is:
      * ``STALE``   — aggregate age exceeds ``_FRESHNESS_STALE_AFTER_DAYS``
      * ``FRESH``   — aggregate age within threshold
      * ``UNKNOWN`` — no contributing source had a reliable timestamp
    """
    sources = [_source_timestamp(p) for p in paths]
    available = [s for s in sources if s["state"] == "AVAILABLE"]

    if not available:
        return {
            "freshness": "UNKNOWN",
            "source_modified_at": None,
            "freshness_age_days": None,
            "freshness_threshold_days": _FRESHNESS_STALE_AFTER_DAYS,
            "sources": sources,
        }

    oldest = max(available, key=lambda s: s["age_days"])
    age = oldest["age_days"]
    return {
        "freshness": "STALE" if age > _FRESHNESS_STALE_AFTER_DAYS else "FRESH",
        "source_modified_at": oldest["modified_at"],
        "freshness_age_days": age,
        "freshness_threshold_days": _FRESHNESS_STALE_AFTER_DAYS,
        "sources": sources,
    }


def get_current_phase():
    """Return the current development phase/sprint."""
    mvp_content = _read_file_safe(MVP_PATH)
    phase = _extract_current_phase(mvp_content) if mvp_content else "UNKNOWN"
    if phase != "UNKNOWN":
        details = f"Found in roadmap/mvp.md (Current section): {phase}"
    else:
        details = "No '## Current' section found in roadmap/mvp.md."
    return {
        "fact": "current_phase",
        # Only docs/roadmap/mvp.md is actually read below; the previous revision
        # also listed docs/project_status.md, which it never opened. Source
        # metadata now reflects what was genuinely read.
        "source": "docs/roadmap/mvp.md",
        "source_type": "DOCUMENT",
        "classification": "IMPLEMENTATION",
        # Status reflects what is known: a "## Current" statement exists in the
        # doc -> DOCUMENTED. Absence -> UNKNOWN. Presence alone is never VERIFIED.
        "status": "DOCUMENTED" if phase != "UNKNOWN" else "UNKNOWN",
        "evidence": details,
        # Freshness reflects the AGE of the evidence file, not the run date.
        # ``last_verified`` is retained for envelope compatibility but no longer
        # claims the content was validated at call time (P0-B.2). ``verified_at``
        # is the explicit P0-C.4.1 field: null because no real verification
        # timestamp exists for a doc-derived claim.
        "last_verified": None,
        "verified_at": None,
        **_freshness(MVP_PATH),
        "data": {
            "phase": phase,
            "details": details,
        }
    }

def get_completed_work():
    """Return completed work items from roadmap, status, and backlog."""
    mvp_content = _read_file_safe(MVP_PATH)
    status_content = _read_file_safe(STATUS_PATH)
    backlog, backlog_err = _read_json_safe(BACKLOG_PATH)
    completed_items = []
    # Extract completed items from the '## Completed' section of the roadmap
    if mvp_content:
        for item in _extract_completed_from_mvp(mvp_content):
            completed_items.append({"item": item, "source": "docs/roadmap/mvp.md"})
    # Extract completed items from status file (only in Completed sections)
    if status_content:
        for item in _extract_completed_from_status(status_content):
            completed_items.append({"item": item, "source": "docs/project_status.md"})
    # Extract completed tasks from backlog (where status is "completed")
    if isinstance(backlog, list):
        for task in backlog:
            if isinstance(task, dict) and task.get("status") == "completed":
                completed_items.append({
                    "item": task.get("title", "Untitled"),
                    "source": "docs/backlog.json"
                })
    # Deduplicate by item and source (simple)
    seen = set()
    unique_completed = []
    for item in completed_items:
        key = (item["item"], item["source"])
        if key not in seen:
            seen.add(key)
            unique_completed.append(item)
    return {
        "fact": "completed_work",
        "source": "docs/roadmap/mvp.md, docs/project_status.md, docs/backlog.json",
        "source_type": "DOCUMENT",
        "classification": "IMPLEMENTATION",
        "status": "DOCUMENTED" if unique_completed else "UNKNOWN",
        "evidence": f"Found {len(unique_completed)} completed items across sources." + (f" Backlog read error: {backlog_err}" if backlog_err else ""),
        "last_verified": None,
        "verified_at": None,
        **_freshness(MVP_PATH, STATUS_PATH, BACKLOG_PATH),
        "data": {
            "completed_items": unique_completed,
            "count": len(unique_completed),
        }
    }

def get_remaining_tasks():
    """Return outstanding tasks from the backlog (excluding completed/cancelled)."""
    backlog, backlog_err = _read_json_safe(BACKLOG_PATH)
    remaining = []
    if isinstance(backlog, list):
        for task in backlog:
            if isinstance(task, dict):
                status = task.get("status", "").lower()
                if status not in ("completed", "cancelled", "done"):
                    remaining.append({
                        "id": task.get("id", ""),
                        "title": task.get("title", ""),
                        "description": task.get("description", ""),
                        "status": task.get("status", ""),
                        "priority": task.get("priority", ""),
                        "category": task.get("category", ""),
                        "source": "docs/backlog.json"
                    })
    return {
        "fact": "remaining_tasks",
        "source": "docs/backlog.json",
        "source_type": "DOCUMENT",
        "classification": "IMPLEMENTATION",
        "status": "DOCUMENTED" if remaining else "UNKNOWN",
        "evidence": f"Found {len(remaining)} remaining tasks in backlog." + (f" Backlog read error: {backlog_err}" if backlog_err else ""),
        "last_verified": None,
        "verified_at": None,
        **_freshness(BACKLOG_PATH),
        "data": {
            "remaining_tasks": remaining,
            "count": len(remaining),
        }
    }

def get_blocked_work():
    """Return blocked tasks and known implementation blockers."""
    backlog, backlog_err = _read_json_safe(BACKLOG_PATH)
    blocked_items = []
    # Blocked tasks from backlog (where status is "blocked")
    if isinstance(backlog, list):
        for task in backlog:
            if isinstance(task, dict) and task.get("status") == "blocked":
                blocked_items.append({
                    "item": task.get("title", "Untitled"),
                    "source": "docs/backlog.json",
                    "type": "task"
                })
    # NOTE: this tool intentionally does NOT assert architectural/blocker claims.
    # A prior revision hardcoded five "architectural gaps" sourced from ADR-043.
    # Those literals were stale (e.g. automation_tasks and the task API now exist)
    # and, worse, were reported with status "DOCUMENTED" — indistinguishable from
    # live data. P0-B.1 removes them rather than substituting new unverified claims.
    #
    # Outstanding architectural questions are NOT blockers the MCP server can
    # verify from static files and are deliberately not asserted here. One
    # confirmed open question (to be resolved elsewhere, not in this tool):
    #   - Canonical AssignmentService (backend/services/automation/assignment_service.py)
    #     vs the shadow AssignmentService in backend/services/autonomous_services.py —
    #     which is the intended production path? Tracked as an open design question,
    #     NOT reported as a verified blocker.
    # Scheduler-related state is a configuration/enablement property (flags), not
    # an implementation gap; it is not determinable from static files.
    live_blocked = [b for b in blocked_items if b.get("type") == "task"]
    has_live_blockers = bool(live_blocked)
    return {
        "fact": "blocked_work",
        "source": "docs/backlog.json",
        "source_type": "DOCUMENT",
        "classification": "IMPLEMENTATION",
        # Only live backlog blockers can yield a non-UNKNOWN status. Absent live
        # blocked tasks, the tool is honest that it cannot verify project-level
        # blockers from the sources available to it.
        "status": "DOCUMENTED" if has_live_blockers else "UNKNOWN",
        "evidence": (
            f"Found {len(live_blocked)} blocked task(s) in docs/backlog.json."
            + (f" Backlog read error: {backlog_err}" if backlog_err else "")
            + (
                " No project-level/architectural blockers are asserted: authoritative "
                "runtime verification (DB schema, FastAPI route table, scheduler "
                "enablement flags, /health/automation) is unavailable to this tool. "
                "This is NOT a verified current project status."
            )
        ),
        "last_verified": None,
        "verified_at": None,
        **_freshness(BACKLOG_PATH),
        "data": {
            "blocked_items": live_blocked,
            "count": len(live_blocked),
            "architectural_blockers_verified": False,
            "note": (
                "Architectural/blocker claims are not reported as facts. "
                "Runtime verification unavailable to this tool."
            ),
        }
    }

def get_next_task():
    """Return the next recommended task from test/next-product-task.md."""
    next_task_content = _read_file_safe(NEXT_TASK_PATH)
    if not next_task_content:
        return {
            "fact": "next_task",
            "source": "test/next-product-task.md",
            "source_type": "DOCUMENT",
            "classification": "IMPLEMENTATION",
            "status": "UNKNOWN",
            "evidence": "Next task file not found or empty.",
            "last_verified": None,
            "verified_at": None,
            **_freshness(NEXT_TASK_PATH),
            "data": {}
        }
    # Extract one-line scalar fields.
    task_name = _read_scalar_field(next_task_content, "Task")
    if not task_name:
        lines = [ln.strip() for ln in next_task_content.splitlines() if ln.strip()]
        task_name = lines[0] if lines else "UNKNOWN"
    current_status = _read_scalar_field(next_task_content, "Current status")
    why = _read_scalar_field(next_task_content, "Why this is next")

    # Parse bullet-list sections. Absent sections are omitted (not fabricated as
    # empty); present-but-empty sections return an empty list.
    sections = _parse_task_sections(next_task_content)
    dependencies = sections.get("dependencies")
    acceptance_criteria = sections.get("acceptance criteria")

    data = {
        "task": task_name,
        "source": _display_path(NEXT_TASK_PATH),
        # current_status is now a bounded one-line field, not the whole raw file.
        "current_status": current_status,
    }
    if dependencies is not None:
        data["dependencies"] = dependencies
    if acceptance_criteria is not None:
        data["acceptance_criteria"] = acceptance_criteria
    if why:
        data["why"] = why

    return {
        "fact": "next_task",
        "source": "test/next-product-task.md",
        "source_type": "DOCUMENT",
        "classification": "IMPLEMENTATION",
        "status": "DOCUMENTED",
        "evidence": f"Next task extracted from {NEXT_TASK_PATH.name}: {task_name}",
        "last_verified": None,
        "verified_at": None,
        **_freshness(NEXT_TASK_PATH),
        "data": data,
    }
