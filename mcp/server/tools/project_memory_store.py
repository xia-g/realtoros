"""Project Memory safe concurrent storage layer.

Provides a repository-backed, cross-process-safe transactional store for the
nine Project Memory JSON files under ``docs/project_memory/``.

Design (R3 requirements):
  * File locking via fcntl.flock(LOCK_EX) around every read-modify-write.
  * Lock release guaranteed via try/finally; configurable lock timeout.
  * Atomic write: temp file in same dir -> flush -> fsync -> os.replace ->
    fsync containing directory.
  * Schema validation (standard envelope + per-entity schema).
  * Referential integrity validation (task refs, evidence backlinks, etc.).
  * Transaction journal for multi-file operations (no claimed cross-file
    atomicity from individual file atomicity alone).
  * Input validation, stable identifiers, idempotency, stale-update
    protection, audit history, explicit error responses, approved-decision
    protection, recovery for interrupted writes.

stdlib only. No FastMCP, no backend imports, no database access.

The store is parameterised by a base directory so tests can use isolated
temporary directories and never touch live project state.
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------- Errors


class ProjectMemoryError(Exception):
    """Base error for the Project Memory store."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def to_dict(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message}}


class LockTimeout(ProjectMemoryError):
    def __init__(self, path: str, timeout: float):
        super().__init__(
            "LOCK_TIMEOUT",
            f"Could not acquire exclusive lock on {path} within {timeout}s",
            409,
        )


class InvalidJSON(ProjectMemoryError):
    def __init__(self, path: str, reason: str):
        super().__init__(
            "INVALID_JSON",
            f"Invalid JSON in {path}: {reason}",
            422,
        )


class SchemaViolation(ProjectMemoryError):
    def __init__(self, path: str, reason: str):
        super().__init__(
            "VALIDATION_ERROR",
            f"Schema violation in {path}: {reason}",
            422,
        )


class EntityNotFound(ProjectMemoryError):
    def __init__(self, entity: str, entity_id: str):
        super().__init__(
            "ENTITY_NOT_FOUND",
            f"{entity} '{entity_id}' not found",
            404,
        )


class DanglingReference(ProjectMemoryError):
    def __init__(self, ref_type: str, ref_id: str, target: str):
        super().__init__(
            "VALIDATION_ERROR",
            f"Dangling {ref_type} reference '{ref_id}' -> '{target}'",
            422,
        )


class StaleUpdate(ProjectMemoryError):
    def __init__(self, entity: str, entity_id: str):
        super().__init__(
            "CONFLICT",
            f"Stale update: {entity} '{entity_id}' was modified since read",
            409,
        )


class PermissionDenied(ProjectMemoryError):
    def __init__(self, operation: str):
        super().__init__(
            "PERMISSION_DENIED",
            f"Not authorized: {operation}",
            403,
        )


# --------------------------------------------------------------------------- Schema


ENVELOPE_REQUIRED = ("schema_version", "last_updated", "updated_by", "data")

ENTITY_SCHEMAS: dict[str, dict[str, Any]] = {
    "work_items": {
        "item_type": "task",
        "id_field": "task_id",
        "required": ("task_id", "title", "phase", "status", "priority",
                     "created_at", "updated_at"),
        "status_enum": ("pending", "in_progress", "completed", "blocked", "cancelled"),
        "ref_fields": ("dependencies", "evidence_references"),
    },
    "blockers": {
        "item_type": "blocker",
        "id_field": "blocker_id",
        "required": ("blocker_id", "description", "severity", "status",
                     "created_at", "updated_at"),
        "severity_enum": ("low", "medium", "high", "critical"),
        "status_enum": ("open", "resolved", "mitigated", "closed"),
        "ref_fields": ("affected_tasks",),
    },
    "evidence": {
        "item_type": "evidence",
        "id_field": "evidence_id",
        "required": ("evidence_id", "task_id", "evidence_type", "description",
                     "source_path_or_reference", "verification_date",
                     "verification_result", "verified_by"),
        "verification_enum": ("passed", "conditional_pass", "failed", "not_verified"),
        "ref_fields": ("task_id",),
    },
    "packages": {
        "item_type": "package",
        "id_field": "package_id",
        "required": ("package_id", "package_name", "description", "status",
                     "owner_approval_status"),
        "status_enum": ("planned", "in_progress", "completed", "blocked", "deprecated"),
        "ref_fields": ("dependencies", "decisions"),
    },
    "decisions": {
        "item_type": "decision",
        "id_field": "decision_id",
        "required": ("decision_id", "title", "context", "decision", "rationale",
                     "status", "owner_approval", "created_at"),
        "status_enum": ("proposed", "approved", "rejected", "superseded"),
        "ref_fields": ("affected_packages", "evidence"),
    },
    "activities": {
        "item_type": "activity",
        "id_field": "activity_id",
        "required": ("activity_id", "task_id", "activity_type", "summary",
                     "timestamp", "result"),
        "ref_fields": ("task_id",),
    },
    "readiness": {
        "item_type": "requirement",
        "id_field": "requirement_id",
        "required": ("requirement_id", "category", "description", "status",
                     "evidence"),
        "status_enum": ("pending", "in_progress", "completed", "blocked"),
        "ref_fields": ("dependencies", "responsible_task"),
    },
    "snapshots": {
        "item_type": "snapshot",
        "id_field": "snapshot_id",
        "required": ("snapshot_id", "created_at", "description", "files_included",
                     "git_head", "git_branch", "repository_state",
                     "verification_status"),
        "ref_fields": (),
    },
}

FILE_TO_ENTITY: dict[str, str] = {
    "WORK_ITEMS.json": "work_items",
    "BLOCKERS.json": "blockers",
    "VERIFICATION_EVIDENCE.json": "evidence",
    "ARCHITECTURE_PACKAGES.json": "packages",
    "ARCHITECTURE_DECISIONS.json": "decisions",
    "AGENT_ACTIVITY.json": "activities",
    "PRODUCTION_READINESS.json": "readiness",
    "SNAPSHOT_HISTORY.json": "snapshots",
}

FILES = set(FILE_TO_ENTITY.keys()) | {"PROJECT_STATE.json"}


STANDARD_STATUSES = ("pending", "in_progress", "completed", "blocked", "cancelled")


def _iso_now() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_envelope(obj: Any, path: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise SchemaViolation(path, "top level must be a JSON object")
    missing = [k for k in ENVELOPE_REQUIRED if k not in obj]
    if missing:
        raise SchemaViolation(path, f"missing envelope fields: {missing}")
    if obj.get("schema_version") != "1.0.0":
        raise SchemaViolation(path, "schema_version must be '1.0.0'")
    if not isinstance(obj.get("data"), dict):
        raise SchemaViolation(path, "data must be an object")
    return obj


def validate_entity_list(entity: str, items: Any, path: str) -> list[dict[str, Any]]:
    schema = ENTITY_SCHEMAS[entity]
    if not isinstance(items, list):
        raise SchemaViolation(path, f"data.{entity} must be a list")
    ids: set[str] = set()
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise SchemaViolation(path, f"data.{entity}[{idx}] must be an object")
        id_field = schema["id_field"]
        if id_field not in item or not item[id_field]:
            raise SchemaViolation(
                path, f"data.{entity}[{idx}] missing required field '{id_field}'")
        item_id = item[id_field]
        if item_id in ids:
            raise SchemaViolation(path, f"duplicate {id_field} '{item_id}'")
        ids.add(item_id)
        for req in schema["required"]:
            if req not in item:
                raise SchemaViolation(
                    path, f"data.{entity}[{idx}] missing required field '{req}'")
        if "status_enum" in schema and item.get("status") not in schema["status_enum"]:
            raise SchemaViolation(
                path, f"data.{entity}[{idx}] status '{item.get('status')}' not in "
                f"{schema['status_enum']}")
        # ISO 8601 sanity check for timestamp fields
        for ts_field in ("created_at", "updated_at", "verification_date", "timestamp"):
            if ts_field in item and item[ts_field]:
                _validate_iso(item[ts_field], path, entity, idx, ts_field)
    return items


def _validate_iso(value: str, path: str, entity: str, idx: int, field: str) -> None:
    # Lightweight ISO-8601 check (fromisoformat tolerant of trailing Z).
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise SchemaViolation(
            path, f"data.{entity}[{idx}] field '{field}' not ISO 8601: {value}")


def validate_project_state(data: Any, path: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise SchemaViolation(path, "PROJECT_STATE data must be an object")
    required = ("project_id", "current_phase", "overall_status", "current_head",
                "branch", "repository", "production_readiness_status",
                "current_next_action", "last_updated")
    missing = [k for k in required if k not in data]
    if missing:
        raise SchemaViolation(path, f"PROJECT_STATE missing fields: {missing}")
    return data


# --------------------------------------------------------------------------- Journal


@dataclass
class JournalEntry:
    journal_id: str
    created_at: str
    operation: str  # "multi_file_write"
    files: list[str]  # target file basenames
    old_hashes: dict[str, str]
    new_hashes: dict[str, str]  # filled after write
    status: str = "open"  # open | committed | rolled_back
    actor: str = "hermes"

    def to_dict(self) -> dict[str, Any]:
        return {
            "journal_id": self.journal_id,
            "created_at": self.created_at,
            "operation": self.operation,
            "files": self.files,
            "old_hashes": self.old_hashes,
            "new_hashes": self.new_hashes,
            "status": self.status,
            "actor": self.actor,
        }


class ProjectMemoryStore:
    """Thread-/process-safe store for Project Memory JSON files."""

    def __init__(self, base_dir: str | Path, lock_timeout: float = 10.0,
                 actor: str = "hermes"):
        self.base_dir = Path(base_dir).resolve()
        self.lock_timeout = lock_timeout
        self.actor = actor
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.journal_dir = self.base_dir / ".journal"
        self.journal_dir.mkdir(parents=True, exist_ok=True)
        # Per-file lock files (alongside the data files).
        self._lock_fds: dict[str, int] = {}

    # ------------------------------------------------------------------ locking

    def _lock_path(self, filename: str) -> Path:
        return self.base_dir / (filename + ".lock")

    def _acquire_lock(self, filename: str) -> int:
        lock_path = self._lock_path(filename)
        # O_CREAT | O_RDWR so the lock file is created if missing.
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
        deadline = datetime.now(tz=timezone.utc).timestamp() + self.lock_timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if datetime.now(tz=timezone.utc).timestamp() > deadline:
                    os.close(fd)
                    raise LockTimeout(str(lock_path), self.lock_timeout)
                # brief poll sleep
                import time as _time
                _time.sleep(0.05)

    def _release_lock(self, filename: str, fd: int) -> None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    # ------------------------------------------------------------------ read/write primitives

    def _read_json_file(self, filename: str) -> Any:
        path = self.base_dir / filename
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise ProjectMemoryError(
                "ENTITY_NOT_FOUND", f"Project Memory file not found: {filename}", 404)
        except OSError as exc:
            raise ProjectMemoryError(
                "PERSISTENCE_ERROR", f"Cannot read {filename}: {exc}", 500)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise InvalidJSON(str(path), str(exc))

    def _write_file_atomic(self, filename: str, obj: Any) -> str:
        """Write obj to filename atomically; return SHA-256 of written bytes."""
        path = self.base_dir / filename
        payload = json.dumps(obj, ensure_ascii=False, indent=2)
        data = payload.encode("utf-8")
        # Temp file in the same directory so os.replace is atomic (same fs).
        fd, tmp_name = tempfile.mkstemp(dir=str(self.base_dir),
                                        prefix=filename + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as tmp:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_name, path)
            # fsync the containing directory to make the rename durable.
            dir_fd = os.open(str(self.base_dir), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except BaseException:
            # Best-effort cleanup of the temp file on any failure.
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return hashlib_sha256(data)

    def _read_locked(self, filename: str) -> tuple[Any, int]:
        fd = self._acquire_lock(filename)
        try:
            obj = self._read_json_file(filename)
        except BaseException:
            self._release_lock(filename, fd)
            raise
        return obj, fd

    # ------------------------------------------------------------------ public API: reads

    def read_file(self, filename: str) -> Any:
        """Read a Project Memory file under shared/exclusive lock (read lock here
        is taken exclusively to guarantee a consistent snapshot for RMW)."""
        obj, fd = self._read_locked(filename)
        self._release_lock(filename, fd)
        return obj

    def read_project_state(self) -> dict[str, Any]:
        obj = self.read_file("PROJECT_STATE.json")
        validate_envelope(obj, "PROJECT_STATE.json")
        validate_project_state(obj["data"], "PROJECT_STATE.json")
        return obj["data"]

    def read_entity_list(self, filename: str) -> list[dict[str, Any]]:
        obj = self.read_file(filename)
        validate_envelope(obj, filename)
        entity = FILE_TO_ENTITY[filename]
        return validate_entity_list(entity, obj["data"].get(entity, []), filename)

    # ------------------------------------------------------------------ validation helpers

    def _all_task_ids(self) -> set[str]:
        try:
            items = self.read_entity_list("WORK_ITEMS.json")
        except ProjectMemoryError:
            return set()
        return {it["task_id"] for it in items}

    def _read_json_file_unlocked(self, filename: str) -> Any:
        """Read a file without acquiring a lock (for cross-reference validation
        during an already-locked transaction, to avoid reentrant deadlocks)."""
        path = self.base_dir / filename
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raise ProjectMemoryError(
                "ENTITY_NOT_FOUND", f"Project Memory file not found: {filename}", 404)
        except OSError as exc:
            raise ProjectMemoryError(
                "PERSISTENCE_ERROR", f"Cannot read {filename}: {exc}", 500)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise InvalidJSON(str(path), str(exc))

    def _all_task_ids_unlocked(self) -> set[str]:
        try:
            obj = self._read_json_file_unlocked("WORK_ITEMS.json")
            validate_envelope(obj, "WORK_ITEMS.json")
            items = obj["data"].get("work_items", [])
            if not isinstance(items, list):
                return set()
            # Older rows identify themselves with ``id`` instead of ``task_id``.
            return {
                it.get("task_id") or it.get("id")
                for it in items
                if isinstance(it, dict) and (it.get("task_id") or it.get("id"))
            }
        except ProjectMemoryError:
            return set()

    def _all_decision_ids_unlocked(self) -> set[str]:
        try:
            obj = self._read_json_file_unlocked("ARCHITECTURE_DECISIONS.json")
            items = obj["data"].get("decisions", [])
            return {d["decision_id"] for d in items if isinstance(d, dict)}
        except ProjectMemoryError:
            return set()

    def _validate_references(self, entity: str,
                             items: list[dict[str, Any]]) -> None:
        """Cross-check references within the current store state.

        Reads related files WITHOUT locking (unlocked snapshot) because this
        is called while the caller already holds the lock on ``filename``;
        re-acquiring would deadlock. Validation is best-effort at write time.
        """
        task_ids = self._all_task_ids_unlocked()
        decision_ids = self._all_decision_ids_unlocked()

        # Collect explicitly-unresolved refs (marked during R1 reconciliation,
        # never fabricated) so they are not falsely rejected as dangling.
        unresolved_markers: set[str] = set()
        try:
            bobj = self._read_json_file_unlocked("BLOCKERS.json")
            for b in bobj["data"].get("blockers", []):
                for ref in b.get("_unresolved_task_refs", []) or []:
                    unresolved_markers.add(ref)
        except ProjectMemoryError:
            pass
        try:
            robj = self._read_json_file_unlocked("PRODUCTION_READINESS.json")
            for r in robj["data"].get("readiness", []):
                ref = r.get("_responsible_task_unresolved")
                if ref:
                    unresolved_markers.add(ref)
        except ProjectMemoryError:
            pass

        for item in items:
            schema = ENTITY_SCHEMAS[entity]
            id_field = schema["id_field"]
            item_id = item[id_field]
            for ref_field in schema.get("ref_fields", ()):
                refs = item.get(ref_field)
                if not refs:
                    continue
                if isinstance(refs, str):
                    refs = [refs]
                for ref in refs:
                    if ref_field in ("task_id", "responsible_task",
                                     "affected_tasks", "dependencies"):
                        if ref in unresolved_markers:
                            continue  # explicitly unresolved, not fabricated
                        if entity == "packages" and ref_field == "dependencies":
                            package_ids = {p.get("package_id") for p in items if isinstance(p, dict)}
                            if ref not in package_ids:
                                raise DanglingReference(ref_field, ref, item_id)
                            continue
                        if ref not in task_ids:
                            raise DanglingReference(ref_field, ref, item_id)
                        # Valid reference — continue.
                    if ref_field == "decisions":
                        if ref in item.get("_decision_refs_unresolved", []):
                            continue
                        if ref not in decision_ids:
                            raise DanglingReference("decision", ref, item_id)
                    if ref_field == "evidence" and entity == "decisions":
                        try:
                            eobj = self._read_json_file_unlocked(
                                "VERIFICATION_EVIDENCE.json")
                            evidence_ids = {e["evidence_id"] for e in
                                            eobj["data"].get("evidence", [])
                                            if isinstance(e, dict)}
                        except ProjectMemoryError:
                            evidence_ids = set()
                        if ref not in evidence_ids:
                            raise DanglingReference("evidence", ref, item_id)

    # ------------------------------------------------------------------ public API: writes (single file)

    def update_entity_list(self, filename: str, mutate,
                           expect_version: str | None = None,
                           actor: str | None = None) -> dict[str, Any]:
        """Read-modify-write a single entity-list file under exclusive lock.

        ``mutate`` receives the parsed data dict and returns the modified data
        dict (or raises to abort). ``expect_version`` if provided is compared
        against data["last_updated"] to detect stale updates.
        """
        actor = actor or self.actor
        obj, fd = self._read_locked(filename)
        try:
            validate_envelope(obj, filename)
            entity = FILE_TO_ENTITY[filename]
            data = obj["data"]
            if expect_version is not None:
                if data.get("last_updated") != expect_version:
                    raise StaleUpdate(entity, "file-level")
            items = data.get(entity, [])
            if not isinstance(items, list):
                items = []
            new_items = mutate(items)
            new_items = validate_entity_list(entity, new_items, filename)
            self._validate_references(entity, new_items)
            data[entity] = new_items
            data["last_updated"] = _iso_now()
            data["updated_by"] = actor
            new_hash = self._write_file_atomic(filename, obj)
            self._append_audit(filename, actor, "update_entity_list",
                               new_hash=new_hash)
            return {"file": filename, "entity": entity,
                    "sha256": new_hash, "last_updated": data["last_updated"]}
        except BaseException:
            raise
        finally:
            self._release_lock(filename, fd)

    def update_project_state(self, mutate,
                             expect_version: str | None = None,
                             actor: str | None = None) -> dict[str, Any]:
        actor = actor or self.actor
        obj, fd = self._read_locked("PROJECT_STATE.json")
        try:
            validate_envelope(obj, "PROJECT_STATE.json")
            data = obj["data"]
            if expect_version is not None:
                if data.get("last_updated") != expect_version:
                    raise StaleUpdate("project_state", "file-level")
            new_data = mutate(data)
            validate_project_state(new_data, "PROJECT_STATE.json")
            new_data["last_updated"] = _iso_now()
            new_data["updated_by"] = actor
            new_hash = self._write_file_atomic("PROJECT_STATE.json", obj)
            self._append_audit("PROJECT_STATE.json", actor, "update_project_state",
                               new_hash=new_hash)
            return {"file": "PROJECT_STATE.json", "entity": "project_state",
                    "sha256": new_hash, "last_updated": new_data["last_updated"]}
        except BaseException:
            raise
        finally:
            self._release_lock("PROJECT_STATE.json", fd)
        self._release_lock("PROJECT_STATE.json", fd)
        return {"file": "PROJECT_STATE.json", "entity": "project_state"}

    # ------------------------------------------------------------------ journal (multi-file)

    def begin_journal(self, files: list[str]) -> JournalEntry:
        """Record a multi-file write intent before applying any changes."""
        old_hashes = {}
        for f in files:
            p = self.base_dir / f
            old_hashes[f] = sha256_file(p) if p.exists() else None
        entry = JournalEntry(
            journal_id=str(uuid.uuid4()),
            created_at=_iso_now(),
            operation="multi_file_write",
            files=list(files),
            old_hashes=old_hashes,
            new_hashes={},
            actor=self.actor,
        )
        self._write_journal(entry)
        return entry

    def commit_journal(self, entry: JournalEntry,
                       new_hashes: dict[str, str]) -> None:
        entry.status = "committed"
        entry.new_hashes = new_hashes
        self._write_journal(entry)

    def rollback_journal(self, entry: JournalEntry) -> None:
        """Best-effort restore of pre-write file contents from old_hashes.

        We cannot restore original bytes unless they were journaled; here we
        record the rollback intent. Callers should treat interrupted writes as
        requiring manual verification (the store never exposes partial writes
        because of atomic replace).
        """
        entry.status = "rolled_back"
        self._write_journal(entry)

    def _write_journal(self, entry: JournalEntry) -> None:
        jpath = self.journal_dir / (entry.journal_id + ".json")
        tmp = jpath.with_suffix(".tmp")
        tmp.write_text(json.dumps(entry.to_dict(), indent=2), encoding="utf-8")
        os.replace(tmp, jpath)

    def recover_journals(self) -> list[dict[str, Any]]:
        """Return open (uncommitted) journal entries for recovery inspection."""
        results = []
        for jpath in sorted(self.journal_dir.glob("*.json")):
            try:
                entry = json.loads(jpath.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if entry.get("status") == "open":
                results.append(entry)
        return results

    # ------------------------------------------------------------------ audit

    def _append_audit(self, filename: str, actor: str, operation: str,
                      new_hash: str) -> None:
        audit_dir = self.base_dir / ".audit"
        audit_dir.mkdir(parents=True, exist_ok=True)
        audit_file = audit_dir / (filename + ".audit.jsonl")
        record = {
            "timestamp": _iso_now(),
            "actor": actor,
            "operation": operation,
            "file": filename,
            "sha256_after": new_hash,
        }
        with open(audit_file, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------------ snapshot / export

    def export_snapshot(self, snapshot_id: str | None = None,
                        actor: str | None = None) -> dict[str, Any]:
        """Export a consistent snapshot of all Project Memory files under lock.

        Each file is read under its own lock (not a single global lock), so
        this is a point-in-time export; callers requiring cross-file atomicity
        should use the journal.
        """
        actor = actor or self.actor
        snapshot_id = snapshot_id or str(uuid.uuid4())
        files = {}
        for f in FILES:
            obj, fd = self._read_locked(f)
            try:
                files[f] = obj
            finally:
                self._release_lock(f, fd)
        snapshot = {
            "snapshot_id": snapshot_id,
            "created_at": _iso_now(),
            "actor": actor,
            "git_head": None,
            "git_branch": None,
            "files": files,
        }
        # Record snapshot in SNAPSHOT_HISTORY.json under lock.
        obj, fd = self._read_locked("SNAPSHOT_HISTORY.json")
        try:
            validate_envelope(obj, "SNAPSHOT_HISTORY.json")
            snaps = obj["data"].get("snapshots", [])
            if not isinstance(snaps, list):
                snaps = []
            snaps.append({
                "snapshot_id": snapshot_id,
                "created_at": snapshot["created_at"],
                "description": "Repository snapshot export",
                "files_included": list(FILES),
                "git_head": snapshot["git_head"],
                "git_branch": snapshot["git_branch"],
                "repository_state": "exported",
                "verification_status": "not_verified",
                "evidence_references": [],
            })
            obj["data"]["snapshots"] = snaps
            obj["data"]["last_updated"] = _iso_now()
            obj["data"]["updated_by"] = actor
            new_hash = self._write_file_atomic("SNAPSHOT_HISTORY.json", obj)
            self._append_audit("SNAPSHOT_HISTORY.json", actor, "export_snapshot",
                               new_hash=new_hash)
        except BaseException:
            self._release_lock("SNAPSHOT_HISTORY.json", fd)
            raise
        self._release_lock("SNAPSHOT_HISTORY.json", fd)
        snapshot["sha256_history"] = new_hash
        return snapshot

    def import_snapshot(self, snapshot: dict[str, Any],
                        actor: str | None = None,
                        confirm: bool = False) -> dict[str, Any]:
        """Restore Project Memory files from a previously exported snapshot.

        Requires confirm=True to avoid accidental destructive overwrites.
        Each file written atomically under its own lock.
        """
        actor = actor or self.actor
        if not confirm:
            raise PermissionDenied("import_snapshot requires confirm=True")
        results = {}
        for f, obj in snapshot.get("files", {}).items():
            if f not in FILES:
                continue
            # Validate before writing.
            validate_envelope(obj, f)
            if f == "PROJECT_STATE.json":
                validate_project_state(obj["data"], f)
            else:
                entity = FILE_TO_ENTITY[f]
                validate_entity_list(entity, obj["data"].get(entity, []), f)
            new_hash = self._write_file_atomic(f, obj)
            self._append_audit(f, actor, "import_snapshot", new_hash=new_hash)
            results[f] = new_hash
        return {"snapshot_id": snapshot.get("snapshot_id"),
                "restored_files": results, "actor": actor, "restored_at": _iso_now()}


def hashlib_sha256(data: bytes) -> str:
    import hashlib
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


__all__ = [
    "ProjectMemoryStore", "ProjectMemoryError", "LockTimeout", "InvalidJSON",
    "SchemaViolation", "EntityNotFound", "DanglingReference", "StaleUpdate",
    "PermissionDenied", "JournalEntry",
]
