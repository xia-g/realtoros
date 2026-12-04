"""MCP Project Memory tools — single source of truth.

Connects MCP Project Memory operations directly to ``docs/project_memory/``
via the safe concurrent storage layer (``project_memory_store.py``).

All current-state reads now use Project Memory instead of legacy static
documents. Write operations implement the P0.5 MCP write interface,
adapted to existing conventions.

Functions here are plain Python callables; they are exposed as MCP tools
via thin ``@mcp.tool`` wrappers in ``mcp/server/main.py``.

No business database access, no production operations, no independent
in-memory state — every read and write touches the canonical
Project Memory storage under ``docs/project_memory/``.
"""

from __future__ import annotations

from pathlib import Path

from typing import Any

from .project_memory_store import (
    ProjectMemoryStore,
    EntityNotFound,
    DanglingReference,
    StaleUpdate,
    SchemaViolation,
    InvalidJSON,
    LockTimeout,
    PermissionDenied,
    ProjectMemoryError,
)

# Default store bound to the repository Project Memory directory.
DEFAULT_STORE = ProjectMemoryStore(
    base_dir=str(Path(__file__).resolve().parents[3] / "docs" / "project_memory"),
    lock_timeout=10.0,
    actor="hermes",
)


def _error(code: str, message: str) -> dict[str, Any]:
    return {"error": {"code": code, "message": message}}


def _ok(data: dict[str, Any] | None = None) -> dict[str, Any]:
    result = {"ok": True}
    if data:
        result["data"] = data
    return result


# ========================================================================
# Read tools — Project Memory is the current-state authority
# ========================================================================

def get_project_state(store: ProjectMemoryStore | None = None) -> dict[str, Any]:
    """Return the canonical project state from PROJECT_STATE.json."""
    s = store or DEFAULT_STORE
    try:
        data = s.read_project_state()
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(data)


def get_architecture_packages(store: ProjectMemoryStore | None = None) -> dict[str, Any]:
    """Return architecture packages from ARCHITECTURE_PACKAGES.json."""
    s = store or DEFAULT_STORE
    try:
        packages = s.read_entity_list("ARCHITECTURE_PACKAGES.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok({"packages": packages})


def get_production_readiness(store: ProjectMemoryStore | None = None) -> dict[str, Any]:
    """Return production readiness requirements from PRODUCTION_READINESS.json."""
    s = store or DEFAULT_STORE
    try:
        reqs = s.read_entity_list("PRODUCTION_READINESS.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok({"requirements": reqs})


def get_blockers(store: ProjectMemoryStore | None = None) -> dict[str, Any]:
    """Return blockers from BLOCKERS.json."""
    s = store or DEFAULT_STORE
    try:
        blockers = s.read_entity_list("BLOCKERS.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok({"blockers": blockers})


def get_task(task_id: str, store: ProjectMemoryStore | None = None) -> dict[str, Any]:
    """Return a single task by ID from WORK_ITEMS.json."""
    s = store or DEFAULT_STORE
    try:
        items = s.read_entity_list("WORK_ITEMS.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    for item in items:
        if item.get("task_id") == task_id:
            return _ok({"task": item})
    return _error("ENTITY_NOT_FOUND", f"task '{task_id}' not found")


def list_tasks(status: str = "", store: ProjectMemoryStore | None = None) -> dict[str, Any]:
    """List tasks from WORK_ITEMS.json, optionally filtered by status."""
    s = store or DEFAULT_STORE
    try:
        items = s.read_entity_list("WORK_ITEMS.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    if status:
        items = [i for i in items if i.get("status") == status]
    return _ok({"tasks": items, "count": len(items)})


def get_current_phase(store: ProjectMemoryStore | None = None) -> dict[str, Any]:
    """Return the current development phase from PROJECT_STATE.json."""
    s = store or DEFAULT_STORE
    try:
        state = s.read_project_state()
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok({
        "phase": state.get("current_phase"),
        "next_action": state.get("current_next_action"),
        "overall_status": state.get("overall_status"),
        "source": "docs/project_memory/PROJECT_STATE.json",
    })


def get_next_task(store: ProjectMemoryStore | None = None) -> dict[str, Any]:
    """Return the next recommended task (highest-priority pending task)."""
    s = store or DEFAULT_STORE
    try:
        items = s.read_entity_list("WORK_ITEMS.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    pending = [i for i in items if i.get("status") == "pending"]
    priority_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    pending.sort(key=lambda i: priority_order.get(i.get("priority", "medium"), 9))
    if not pending:
        return _ok({"task": None, "message": "No pending tasks"})
    return _ok({"task": pending[0]})


# ========================================================================
# Write tools — Project Memory atomic writes
# ========================================================================

def update_project_state(field_updates: dict[str, Any],
                         expect_version: str | None = None,
                         store: ProjectMemoryStore | None = None,
                         actor: str | None = None) -> dict[str, Any]:
    """Atomically update fields of PROJECT_STATE.json."""
    s = store or DEFAULT_STORE
    try:
        def mutate(data: dict[str, Any]) -> dict[str, Any]:
            data.update(field_updates)
            return data
        res = s.update_project_state(mutate, expect_version=expect_version,
                                     actor=actor)
    except StaleUpdate as exc:
        return _error(exc.code, exc.message)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def create_task(task_data: dict[str, Any],
                store: ProjectMemoryStore | None = None,
                actor: str | None = None) -> dict[str, Any]:
    """Create a new task in WORK_ITEMS.json (idempotent: rejects duplicate ID)."""
    s = store or DEFAULT_STORE
    task_id = task_data.get("task_id")
    if not task_id:
        return _error("INVALID_PARAMS", "task_id is required")
    try:
        existing = s.read_entity_list("WORK_ITEMS.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    if any(i.get("task_id") == task_id for i in existing):
        return _error("CONFLICT", f"task '{task_id}' already exists")
    task = {
        "task_id": task_id,
        "title": task_data.get("title", ""),
        "description": task_data.get("description", ""),
        "phase": task_data.get("phase", ""),
        "architecture_package": task_data.get("architecture_package", ""),
        "status": task_data.get("status", "pending"),
        "priority": task_data.get("priority", "medium"),
        "dependencies": task_data.get("dependencies", []),
        "assigned_agent": task_data.get("assigned_agent", ""),
        "created_at": task_data.get("created_at") or _iso_now(),
        "updated_at": task_data.get("updated_at") or _iso_now(),
        "acceptance_criteria": task_data.get("acceptance_criteria", []),
        "implementation_summary": task_data.get("implementation_summary", ""),
        "verification_status": task_data.get("verification_status", "not_verified"),
        "evidence_references": task_data.get("evidence_references", []),
        "modified_files": task_data.get("modified_files", []),
        "unresolved_issues": task_data.get("unresolved_issues", []),
        "next_action": task_data.get("next_action", ""),
    }
    try:
        res = s.update_entity_list(
            "WORK_ITEMS.json", lambda items: items + [task], actor=actor)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def update_task_status(task_id: str, status: str,
                       expect_version: str | None = None,
                       store: ProjectMemoryStore | None = None,
                       actor: str | None = None) -> dict[str, Any]:
    """Atomically update a task's status."""
    s = store or DEFAULT_STORE
    allowed = ("pending", "in_progress", "completed", "blocked", "cancelled")
    if status not in allowed:
        return _error("INVALID_PARAMS",
                      f"status must be one of {allowed}")
    try:
        def mutate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            for item in items:
                if item.get("task_id") == task_id:
                    item["status"] = status
                    item["updated_at"] = _iso_now()
                    return items
            raise EntityNotFound("task", task_id)
        res = s.update_entity_list("WORK_ITEMS.json", mutate,
                                   expect_version=expect_version, actor=actor)
    except (StaleUpdate, EntityNotFound) as exc:
        return _error(exc.code, exc.message)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def update_task_progress(task_id: str, progress_update: dict[str, Any],
                         store: ProjectMemoryStore | None = None,
                         actor: str | None = None) -> dict[str, Any]:
    """Record progress on a task (implementation_summary, next_action, etc.)."""
    s = store or DEFAULT_STORE
    try:
        def mutate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            for item in items:
                if item.get("task_id") == task_id:
                    item.update(progress_update)
                    item["updated_at"] = _iso_now()
                    return items
            raise EntityNotFound("task", task_id)
        res = s.update_entity_list("WORK_ITEMS.json", mutate, actor=actor)
    except EntityNotFound as exc:
        return _error(exc.code, exc.message)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def register_blocker(blocker_data: dict[str, Any],
                     store: ProjectMemoryStore | None = None,
                     actor: str | None = None) -> dict[str, Any]:
    """Register a new blocker in BLOCKERS.json."""
    s = store or DEFAULT_STORE
    blocker_id = blocker_data.get("blocker_id")
    if not blocker_id:
        return _error("INVALID_PARAMS", "blocker_id is required")
    try:
        existing = s.read_entity_list("BLOCKERS.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    if any(b.get("blocker_id") == blocker_id for b in existing):
        return _error("CONFLICT", f"blocker '{blocker_id}' already exists")
    blocker = {
        "blocker_id": blocker_id,
        "description": blocker_data.get("description", ""),
        "severity": blocker_data.get("severity", "medium"),
        "affected_tasks": blocker_data.get("affected_tasks", []),
        "owner": blocker_data.get("owner", ""),
        "status": blocker_data.get("status", "open"),
        "resolution": blocker_data.get("resolution", ""),
        "created_at": blocker_data.get("created_at") or _iso_now(),
        "updated_at": blocker_data.get("updated_at") or _iso_now(),
    }
    try:
        res = s.update_entity_list(
            "BLOCKERS.json", lambda items: items + [blocker], actor=actor)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def register_decision(decision_data: dict[str, Any],
                      store: ProjectMemoryStore | None = None,
                      actor: str | None = None) -> dict[str, Any]:
    """Register an architecture decision in ARCHITECTURE_DECISIONS.json."""
    s = store or DEFAULT_STORE
    decision_id = decision_data.get("decision_id")
    if not decision_id:
        return _error("INVALID_PARAMS", "decision_id is required")
    for field in ("title", "context", "decision", "rationale", "status"):
        if not decision_data.get(field):
            return _error("INVALID_PARAMS", f"{field} is required")
    try:
        existing = s.read_entity_list("ARCHITECTURE_DECISIONS.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    if any(d.get("decision_id") == decision_id for d in existing):
        return _error("CONFLICT", f"decision '{decision_id}' already exists")
    decision = {
        "decision_id": decision_id,
        "title": decision_data["title"],
        "context": decision_data["context"],
        "decision": decision_data["decision"],
        "rationale": decision_data["rationale"],
        "status": decision_data["status"],
        "owner_approval": decision_data.get("owner_approval", ""),
        "affected_packages": decision_data.get("affected_packages", []),
        "consequences": decision_data.get("consequences", []),
        "open_questions": decision_data.get("open_questions", []),
        "supersedes": decision_data.get("supersedes", ""),
        "evidence": decision_data.get("evidence", []),
        "created_at": decision_data.get("created_at") or _iso_now(),
        "updated_at": decision_data.get("updated_at") or _iso_now(),
    }
    try:
        res = s.update_entity_list(
            "ARCHITECTURE_DECISIONS.json", lambda items: items + [decision],
            actor=actor)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def update_decision(decision_id: str, updates: dict[str, Any],
                    store: ProjectMemoryStore | None = None,
                    actor: str | None = None) -> dict[str, Any]:
    """Atomically update fields of an existing architecture decision."""
    s = store or DEFAULT_STORE
    immutable = {"decision_id", "created_at"}

    def mutate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for item in items:
            if item.get("decision_id") == decision_id:
                item.update({k: v for k, v in updates.items() if k not in immutable})
                item["updated_at"] = _iso_now()
                return items
        raise EntityNotFound("decision", decision_id)

    try:
        res = s.update_entity_list("ARCHITECTURE_DECISIONS.json", mutate,
                                   actor=actor)
    except EntityNotFound as exc:
        return _error(exc.code, exc.message)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def resolve_blocker(blocker_id: str, resolution: str,
                    store: ProjectMemoryStore | None = None,
                    actor: str | None = None) -> dict[str, Any]:
    """Mark a blocker resolved with a resolution description."""
    s = store or DEFAULT_STORE
    try:
        def mutate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            for item in items:
                if item.get("blocker_id") == blocker_id:
                    item["status"] = "resolved"
                    item["resolution"] = resolution
                    item["updated_at"] = _iso_now()
                    return items
            raise EntityNotFound("blocker", blocker_id)
        res = s.update_entity_list("BLOCKERS.json", mutate, actor=actor)
    except EntityNotFound as exc:
        return _error(exc.code, exc.message)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def update_blocker(blocker_id: str, updates: dict[str, Any],
                   store: ProjectMemoryStore | None = None,
                   actor: str | None = None) -> dict[str, Any]:
    """Atomically update fields of an existing blocker (status, resolution, ...)."""
    s = store or DEFAULT_STORE
    immutable = {"blocker_id", "created_at"}

    def mutate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for item in items:
            if item.get("blocker_id") == blocker_id:
                item.update({k: v for k, v in updates.items() if k not in immutable})
                item["updated_at"] = _iso_now()
                return items
        raise EntityNotFound("blocker", blocker_id)

    try:
        res = s.update_entity_list("BLOCKERS.json", mutate, actor=actor)
    except EntityNotFound as exc:
        return _error(exc.code, exc.message)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def register_verification_evidence(evidence_data: dict[str, Any],
                                   store: ProjectMemoryStore | None = None,
                                   actor: str | None = None) -> dict[str, Any]:
    """Register verification evidence in VERIFICATION_EVIDENCE.json."""
    s = store or DEFAULT_STORE
    evidence_id = evidence_data.get("evidence_id")
    if not evidence_id:
        return _error("INVALID_PARAMS", "evidence_id is required")
    task_id = evidence_data.get("task_id")
    if not task_id:
        return _error("INVALID_PARAMS", "task_id is required")
    try:
        existing = s.read_entity_list("VERIFICATION_EVIDENCE.json")
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    if any(e.get("evidence_id") == evidence_id for e in existing):
        return _error("CONFLICT", f"evidence '{evidence_id}' already exists")
    evidence = {
        "evidence_id": evidence_id,
        "task_id": task_id,
        "evidence_type": evidence_data.get("evidence_type", ""),
        "description": evidence_data.get("description", ""),
        "source_path_or_reference": evidence_data.get("source_path_or_reference", ""),
        "sha256_if_available": evidence_data.get("sha256_if_available", ""),
        "verification_date": evidence_data.get("verification_date") or _iso_now(),
        "verification_result": evidence_data.get("verification_result", "not_verified"),
        "verified_by": evidence_data.get("verified_by", actor or "hermes"),
    }
    try:
        res = s.update_entity_list(
            "VERIFICATION_EVIDENCE.json",
            lambda items: items + [evidence], actor=actor)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def record_agent_activity(activity_data: dict[str, Any],
                          store: ProjectMemoryStore | None = None,
                          actor: str | None = None) -> dict[str, Any]:
    """Record an agent activity in AGENT_ACTIVITY.json."""
    s = store or DEFAULT_STORE
    activity_id = activity_data.get("activity_id")
    if not activity_id:
        return _error("INVALID_PARAMS", "activity_id is required")
    activity = {
        "activity_id": activity_id,
        "task_id": activity_data.get("task_id", ""),
        "activity_type": activity_data.get("activity_type", ""),
        "summary": activity_data.get("summary", ""),
        "timestamp": activity_data.get("timestamp") or _iso_now(),
        "affected_artifacts": activity_data.get("affected_artifacts", []),
        "result": activity_data.get("result", ""),
    }
    try:
        res = s.update_entity_list(
            "AGENT_ACTIVITY.json", lambda items: items + [activity], actor=actor)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def update_production_readiness(readiness_update: dict[str, Any],
                                store: ProjectMemoryStore | None = None,
                                actor: str | None = None) -> dict[str, Any]:
    """Atomically update production readiness requirements."""
    s = store or DEFAULT_STORE
    try:
        def mutate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            rid = readiness_update.get("requirement_id")
            if rid:
                for item in items:
                    if item.get("requirement_id") == rid:
                        item.update(readiness_update)
                        return items
            items.append(readiness_update)
            return items
        res = s.update_entity_list("PRODUCTION_READINESS.json", mutate, actor=actor)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def export_project_state(snapshot_id: str | None = None,
                         store: ProjectMemoryStore | None = None,
                         actor: str | None = None) -> dict[str, Any]:
    """Export a consistent repository snapshot of all Project Memory files."""
    s = store or DEFAULT_STORE
    try:
        snap = s.export_snapshot(snapshot_id=snapshot_id, actor=actor)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(snap)


def import_project_state(snapshot: dict[str, Any],
                         confirm: bool = False,
                         store: ProjectMemoryStore | None = None,
                         actor: str | None = None) -> dict[str, Any]:
    """Restore Project Memory files from a snapshot (confirm=True required)."""
    s = store or DEFAULT_STORE
    try:
        res = s.import_snapshot(snapshot, actor=actor, confirm=confirm)
    except PermissionDenied as exc:
        return _error(exc.code, exc.message)
    except ProjectMemoryError as exc:
        return _error(exc.code, exc.message)
    return _ok(res)


def _iso_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


__all__ = [
    "get_project_state", "get_architecture_packages", "get_production_readiness",
    "get_blockers", "get_task", "list_tasks", "get_current_phase", "get_next_task",
    "update_project_state", "create_task", "update_task_status",
    "update_task_progress", "register_blocker", "resolve_blocker",
    "register_verification_evidence", "record_agent_activity",
    "update_production_readiness", "export_project_state", "import_project_state",
    "DEFAULT_STORE",
]
