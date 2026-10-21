"""Deterministic project-memory document index (Phase 1).

Read-only indexer over an explicit allowlist of Markdown documents and
``docs/backlog.json``.  It provides content search with snippets, document
retrieval by relative path, and a coverage report.  No database, no LLM, no
network access: every result links back to a real repository path.

Persistence: an optional JSON snapshot (default under
``$XDG_STATE_HOME/realtoros/mcp-memory/index.json``, override with
``REALTOROS_MCP_MEMORY_INDEX``).  The snapshot is local state, never committed.
If persisting is disabled the index lives only in memory.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

INDEX_VERSION = 2
MAX_DOC_BYTES = 5_000_000
REPO_ROOT = Path(__file__).resolve().parents[2]

_EXCLUDED_DIR_PARTS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".next",
    "dist",
    "build",
    ".hermes",
}
_EXCLUDED_SUFFIXES = {
    ".bak",
    ".backup",
    ".patch",
    ".diff",
    ".pyc",
    ".pyo",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".log",
    ".tmp",
    ".swp",
    ".pem",
    ".key",
}
_EXCLUDED_NAMES = {
    ".ds_store",
    "id_rsa",
    "id_ed25519",
    "credentials",
    "credentials.json",
}
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_LINK_RE = re.compile(r"\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_SECRET_RE = re.compile(
    r"(?i)(-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|SECRET_KEY\s*=\s*[^\s\"']{12,}"
    r"|DATABASE_URL\s*=\s*[^\s\"']{12,}"
    r"|API_KEY\s*=\s*[^\s\"']{12,}"
    r"|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,})"
)

_CACHE: "ProjectMemoryIndex | None" = None
_CACHE_LOCK = threading.Lock()


def default_index_path() -> Path:
    """Return the local (non-repository) snapshot path."""
    override = os.environ.get("REALTOROS_MCP_MEMORY_INDEX")
    if override:
        return Path(override).expanduser()
    state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return state / "realtoros" / "mcp-memory" / "index.json"


def _snapshot_identity(path: Path) -> tuple[int, int, int] | None:
    """Cheap identity of the snapshot file on disk.

    A writer publish produces a new inode/size/mtime, so including this in the
    cache key lets a warm process notice a freshly published snapshot instead of
    serving a stale in-memory build until restart.
    """
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _git_head(root: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return out.stdout.strip() if out.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _git_state(root: Path) -> dict[str, Any]:
    """Return one Git snapshot: HEAD + per-path worktree state.

    Uses a single ``git status --porcelain=v1 -z`` invocation. On any Git
    failure the result is explicitly unavailable; callers must not claim
    HEAD provenance or freshness in that case.
    """
    head = _git_head(root)
    files: dict[str, str] = {}
    try:
        out = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "head": None, "files": {}, "error": type(exc).__name__}
    if out.returncode != 0:
        return {"available": False, "head": None, "files": {}, "error": "git-status-failed"}

    tokens = [token for token in out.stdout.split("\0") if token]
    index = 0
    while index < len(tokens):
        entry = tokens[index]
        index += 1
        if len(entry) < 3:
            continue
        xy, path = entry[:2], entry[3:]
        if "R" in xy or "C" in xy:
            # With -z, the original path follows the new path as its own token.
            original = tokens[index] if index < len(tokens) else None
            index += 1
            if original:
                files[original] = "DELETED"
            files[path] = "RENAMED"
        elif xy == "??":
            files[path] = "UNTRACKED"
        elif "D" in xy:
            files[path] = "DELETED"
        else:
            files[path] = "DIRTY"
    return {"available": head is not None, "head": head, "files": files, "error": None}


def _path_state(rel: str, git: dict[str, Any]) -> str:
    if not git.get("available"):
        return "UNKNOWN"
    return git.get("files", {}).get(rel, "HEAD")


def _worktree_signature(git: dict[str, Any], paths: Iterable[str] | None = None) -> str:
    if not git.get("available"):
        return "UNKNOWN"
    files = git.get("files", {})
    if paths is not None:
        selected = set(paths)
        files = {k: v for k, v in files.items() if k in selected}
    payload = json.dumps(
        {"head": git.get("head"), "files": sorted(files.items())},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _source_candidates(root: Path) -> Iterable[Path]:
    """Code/config candidates used only for the P0 code fingerprint."""
    for base in ("backend", "mcp", "tests"):
        directory = root / base
        if not directory.is_dir():
            continue
        for path in directory.rglob("*.py"):
            if not any(part in _EXCLUDED_DIR_PARTS for part in path.parts):
                yield path
    alembic = root / "alembic.ini"
    if alembic.is_file():
        yield alembic


def _paths_fingerprint(root: Path, paths: Iterable[Path]) -> str:
    parts = []
    for path in paths:
        try:
            rel = path.relative_to(root).as_posix()
            stat = path.stat()
        except OSError:
            continue
        parts.append(f"{rel}\0{stat.st_mtime_ns}\0{stat.st_size}")
    return hashlib.sha256("\n".join(sorted(parts)).encode("utf-8")).hexdigest()


def _code_fingerprint(root: Path) -> str:
    return _paths_fingerprint(root, _source_candidates(root))


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _classify(rel: PurePosixPath) -> tuple[bool, str | None, str | None]:
    """Return (allowed, category, exclusion_reason)."""
    parts = rel.parts
    lowered = [p.lower() for p in parts]

    if any(p in _EXCLUDED_DIR_PARTS for p in lowered):
        return False, None, "excluded directory"
    name = rel.name.lower()
    if name.startswith(".env") or name in _EXCLUDED_NAMES:
        return False, None, "sensitive name"
    if any(name.endswith(suffix) for suffix in _EXCLUDED_SUFFIXES):
        return False, None, "excluded file type"
    if rel.suffix.lower() == ".md":
        if len(parts) == 1:
            # Root Markdown: hidden dotfiles are local agent config, not docs.
            if name.startswith("."):
                return False, None, "hidden file"
            return True, "operations", None
        if parts[0] == "test":
            return True, "testing/evidence", None
        if parts[0] != "docs":
            return False, None, "outside docs/test roots"
        rest = parts[1:]
        if rest[0] == "generated":
            return True, "generated", None
        if rest[0] in {"reviews", "audits"}:
            return True, "testing/evidence", None
        if rest[0] == "adr":
            return True, "canonical/adr", None
        if rest[0] == "roadmap":
            return True, "canonical/roadmap", None
        if rest[0] in {"sprints", "releases"}:
            return True, "implementation/status", None
        if rest[0] in {"epics", "capabilities", "ui", "accounting"}:
            return True, "product", None
        if rest[0] == "domain":
            return True, "data-model", None
        if rest[0] == "skills":
            return True, "operations/agent", None
        if rest[0] == "architecture":
            if name == "mcp-project-memory-evidence.md":
                return True, "testing/evidence", None
            return True, "canonical/architecture", None
        if name in {"project_status.md", "development_rules.md"}:
            return True, "canonical/status", None
        if name.startswith(("epic3-", "sync_report", "checkpoint", "stream01-")):
            return True, "historical/reports", None
        if name in {"ai-agent-roles.md", "users.md"}:
            return True, "operations/agent", None
        if name == "ROADMAP_post_v3.0.md":
            return True, "historical/roadmap", None
        return True, "reference", None
    if rel.as_posix() == "docs/backlog.json":
        return True, "planning/backlog", None
    return False, None, "not an allowed document type"


def _read_document(
    path: Path,
    rel: str,
    category: str,
    commit: str | None,
    provenance: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw = path.read_bytes()
    if len(raw) > MAX_DOC_BYTES:
        raise ValueError(f"document too large ({len(raw)} bytes)")
    text = raw.decode("utf-8", errors="replace")
    headings = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        m = _HEADING_RE.match(line)
        if m:
            headings.append({"level": len(m.group(1)), "title": m.group(2), "line": lineno})
    links = []
    for m in _LINK_RE.finditer(text):
        target = m.group(2)
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        resolved = (PurePosixPath(rel).parent / target).as_posix()
        links.append({"text": m.group(1), "target": target, "resolved": resolved})
    return {
        "path": rel,
        "category": category,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
        "lines": len(text.splitlines()),
        "indexed_at": _now(),
        "commit": commit,
        "provenance": provenance or {},
        "headings": headings,
        "links": links,
        "content": text,
    }


def _iter_candidates(root: Path) -> Iterable[Path]:
    for item in root.iterdir():
        if item.is_file():
            yield item
    for base in (root / "docs", root / "test"):
        if base.is_dir():
            yield from (p for p in base.rglob("*") if p.is_file())


def _fingerprint(root: Path) -> str:
    """Cheap source fingerprint (path + mtime + size), no content reads."""
    parts = []
    for path in _iter_candidates(root):
        rel = path.relative_to(root).as_posix()
        try:
            stat = path.stat()
        except OSError:
            continue
        parts.append(f"{rel}\0{stat.st_mtime_ns}\0{stat.st_size}")
    return hashlib.sha256("\n".join(sorted(parts)).encode("utf-8")).hexdigest()


class ProjectMemoryIndex:
    """Build, persist, search and retrieve the project document index."""

    def __init__(
        self,
        root: Path | str,
        index_path: Path | str | None = None,
        *,
        persist: bool = False,
    ) -> None:
        self.root = Path(root).resolve()
        self.index_path = Path(index_path) if index_path else default_index_path()
        self.persist = persist
        #: Where this instance came from: "SNAPSHOT" (loaded from disk) or "MEMORY" (built here).
        self.origin: str = "MEMORY"
        #: Why it is in memory: "MISSING" (no file), "INVALID" (file rejected), "LOADED".
        self.load_state: str = "MISSING"
        #: Identity of the snapshot file this instance corresponds to (see _snapshot_identity).
        self.snapshot_identity: tuple[int, int, int] | None = None
        self.documents: list[dict[str, Any]] = []
        self.excluded: list[dict[str, str]] = []
        self.errors: list[dict[str, str]] = []
        self.commit: str | None = None
        self.head_commit: str | None = None
        self.git_available: bool = False
        self.worktree_signature: str = "UNKNOWN"
        self.code_worktree_signature: str = "UNKNOWN"
        self.worktree_state: str = "UNKNOWN"
        self.code_fingerprint: str | None = None
        self.dirty_sources: int = 0
        self.untracked_sources: int = 0
        self.built_at: str | None = None
        self.fingerprint: str | None = None
        self.counts: dict[str, int] = {}

    # ── discovery ────────────────────────────────────────────────────
    def _candidates(self) -> Iterable[Path]:
        return _iter_candidates(self.root)

    def build(self) -> "ProjectMemoryIndex":
        git = _git_state(self.root)
        commit = git.get("head") if git.get("available") else None
        candidate_paths = list(self._candidates())
        docs_rels = {path.relative_to(self.root).as_posix() for path in candidate_paths}
        code_rels = {
            path.relative_to(self.root).as_posix()
            for path in _source_candidates(self.root)
        }
        fingerprint = _fingerprint(self.root)
        code_fingerprint = _code_fingerprint(self.root)
        worktree_signature = _worktree_signature(git, docs_rels)
        code_worktree_signature = _worktree_signature(git, code_rels)
        observed_at = _now()
        previous: dict[str, dict[str, Any]] = {}
        if self.index_path.exists():
            try:
                loaded = json.loads(self.index_path.read_text(encoding="utf-8"))
                previous = {d["path"]: d for d in loaded.get("documents", [])}
            except (OSError, ValueError, KeyError):
                previous = {}

        discovered = eligible = 0
        documents: list[dict[str, Any]] = []
        excluded: list[dict[str, str]] = []
        errors: list[dict[str, str]] = []
        seen: set[str] = set()

        for path in candidate_paths:
            rel = path.relative_to(self.root).as_posix()
            if rel in seen:
                continue
            seen.add(rel)
            discovered += 1
            allowed, category, reason = _classify(PurePosixPath(rel))
            if not allowed:
                excluded.append({"path": rel, "reason": reason or "not allowed"})
                continue
            eligible += 1
            state = _path_state(rel, git)
            if state == "DELETED":
                excluded.append({"path": rel, "reason": "deleted"})
                continue
            dirty = state in {"DIRTY", "UNTRACKED", "RENAMED"}
            provenance = {
                "state": state,
                "dirty": dirty,
                "untracked": state == "UNTRACKED",
                "head_commit": commit if state == "HEAD" else None,
                "git_available": bool(git.get("available")),
                "observed_at": observed_at,
            }
            doc_commit = commit if state == "HEAD" else None
            try:
                doc = _read_document(
                    path, rel, category or "reference", doc_commit, provenance
                )
            except (OSError, ValueError) as exc:
                errors.append({"path": rel, "error": f"{type(exc).__name__}: {exc}"})
                continue
            if _SECRET_RE.search(doc["content"]):
                excluded.append({"path": rel, "reason": "secret-like content"})
                continue
            old = previous.get(rel)
            if old and old.get("sha256") == doc["sha256"]:
                doc["indexed_at"] = old.get("indexed_at", doc["indexed_at"])
            documents.append(doc)

        documents.sort(key=lambda d: d["path"])
        excluded.sort(key=lambda d: d["path"])
        errors.sort(key=lambda d: d["path"])
        self.documents = documents
        self.excluded = excluded
        self.errors = errors
        self.commit = commit
        self.head_commit = commit
        self.git_available = bool(git.get("available"))
        self.worktree_signature = worktree_signature
        self.code_worktree_signature = code_worktree_signature
        self.worktree_state = (
            "UNKNOWN"
            if not self.git_available
            else ("DIRTY" if git.get("files") else "CLEAN")
        )
        self.code_fingerprint = code_fingerprint
        self.dirty_sources = sum(
            1 for value in git.get("files", {}).values() if value in {"DIRTY", "RENAMED"}
        )
        self.untracked_sources = sum(
            1 for value in git.get("files", {}).values() if value == "UNTRACKED"
        )
        self.built_at = _now()
        self.fingerprint = fingerprint
        self.counts = {
            "discovered": discovered,
            "eligible": eligible,
            "included": len(documents),
            "excluded": len(excluded),
            "errors": len(errors),
        }
        if self.persist:
            try:
                self.save()
            except OSError:
                # Snapshot is an optimization; search still works in memory.
                pass
        return self

    # ── persistence ──────────────────────────────────────────────────
    def to_dict(self) -> dict[str, Any]:
        return {
            "version": INDEX_VERSION,
            "root": str(self.root),
            "commit": self.commit,
            "head_commit": self.head_commit,
            "git_available": self.git_available,
            "worktree_signature": self.worktree_signature,
            "code_worktree_signature": self.code_worktree_signature,
            "worktree_state": self.worktree_state,
            "dirty_sources": self.dirty_sources,
            "untracked_sources": self.untracked_sources,
            "built_at": self.built_at,
            "fingerprint": self.fingerprint,
            "docs_fingerprint": self.fingerprint,
            "code_fingerprint": self.code_fingerprint,
            "provenance": {
                "git_available": self.git_available,
                "head_commit": self.head_commit,
                "worktree_state": self.worktree_state,
                "worktree_signature": self.worktree_signature,
            },
            "counts": self.counts,
            "documents": self.documents,
            "excluded": self.excluded,
            "errors": self.errors,
        }

    def save(self) -> Path:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(self.index_path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=2),
            encoding="utf-8",
        )
        tmp.replace(self.index_path)
        return self.index_path

    @classmethod
    def load(cls, root: Path | str, index_path: Path | str | None = None) -> "ProjectMemoryIndex":
        index = cls(root, index_path)
        data = json.loads(index.index_path.read_text(encoding="utf-8"))
        index.documents = list(data.get("documents", []))
        index.excluded = list(data.get("excluded", []))
        index.errors = list(data.get("errors", []))
        index.commit = data.get("commit")
        index.head_commit = data.get("head_commit")
        index.git_available = bool(data.get("git_available"))
        index.worktree_signature = data.get("worktree_signature", "UNKNOWN")
        index.code_worktree_signature = data.get("code_worktree_signature", "UNKNOWN")
        index.worktree_state = data.get("worktree_state", "UNKNOWN")
        index.dirty_sources = int(data.get("dirty_sources", 0))
        index.untracked_sources = int(data.get("untracked_sources", 0))
        index.built_at = data.get("built_at")
        index.fingerprint = data.get("fingerprint")
        index.code_fingerprint = data.get("code_fingerprint")
        index.counts = dict(data.get("counts", {}))
        index.origin = "SNAPSHOT"
        index.load_state = "LOADED"
        return index

    @classmethod
    def load_valid(
        cls,
        root: Path | str,
        index_path: Path | str | None = None,
        *,
        expected_fingerprint: str | None = None,
        expected_worktree_signature: str | None = None,
    ) -> "ProjectMemoryIndex | None":
        """Load a snapshot only if it belongs to this root and is current.

        Rejects corrupt JSON, foreign roots, wrong schema versions, stale
        fingerprints, stale worktree provenance, missing documents and
        content-hash mismatches. A rejected snapshot is never partially used.
        """
        index = cls(root, index_path)
        try:
            data = json.loads(index.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if data.get("version") != INDEX_VERSION:
            return None
        if Path(str(data.get("root", ""))).resolve() != index.root:
            return None
        if expected_fingerprint and data.get("fingerprint") != expected_fingerprint:
            return None
        if (
            expected_worktree_signature
            and data.get("worktree_signature") != expected_worktree_signature
        ):
            return None

        documents = list(data.get("documents", []))
        for doc in documents:
            path = index.root / str(doc.get("path", ""))
            try:
                if not path.is_file() or _file_sha256(path) != doc.get("sha256"):
                    return None
            except OSError:
                return None

        index.documents = documents
        index.excluded = list(data.get("excluded", []))
        index.errors = list(data.get("errors", []))
        index.commit = data.get("commit")
        index.head_commit = data.get("head_commit")
        index.git_available = bool(data.get("git_available"))
        index.worktree_signature = data.get("worktree_signature", "UNKNOWN")
        index.code_worktree_signature = data.get("code_worktree_signature", "UNKNOWN")
        index.worktree_state = data.get("worktree_state", "UNKNOWN")
        index.dirty_sources = int(data.get("dirty_sources", 0))
        index.untracked_sources = int(data.get("untracked_sources", 0))
        index.built_at = data.get("built_at")
        index.fingerprint = data.get("fingerprint")
        index.code_fingerprint = data.get("code_fingerprint")
        index.counts = dict(data.get("counts", {}))
        index.origin = "SNAPSHOT"
        index.load_state = "LOADED"
        return index

    def status(self) -> dict[str, Any]:
        """Separate documentation, code and worktree freshness dimensions."""
        docs_fingerprint = _fingerprint(self.root)
        code_fingerprint = _code_fingerprint(self.root)
        git = _git_state(self.root)
        docs_rels = {
            path.relative_to(self.root).as_posix() for path in _iter_candidates(self.root)
        }
        code_rels = {
            path.relative_to(self.root).as_posix()
            for path in _source_candidates(self.root)
        }
        docs_signature = _worktree_signature(git, docs_rels)
        code_signature = _worktree_signature(git, code_rels)
        docs_freshness = (
            "UNKNOWN"
            if not git.get("available")
            else (
                "FRESH"
                if self.fingerprint == docs_fingerprint
                and self.worktree_signature == docs_signature
                else "STALE"
            )
        )
        code_freshness = (
            "UNKNOWN"
            if self.code_fingerprint is None
            else (
                "FRESH"
                if self.code_fingerprint == code_fingerprint
                and self.code_worktree_signature == code_signature
                else "STALE"
            )
        )
        dirty = sum(
            1 for value in git.get("files", {}).values() if value in {"DIRTY", "RENAMED"}
        )
        untracked = sum(
            1 for value in git.get("files", {}).values() if value == "UNTRACKED"
        )
        docs_dirty = sum(
            1
            for path, value in git.get("files", {}).items()
            if path in docs_rels and value in {"DIRTY", "RENAMED"}
        )
        docs_untracked = sum(
            1
            for path, value in git.get("files", {}).items()
            if path in docs_rels and value == "UNTRACKED"
        )
        code_dirty = sum(
            1
            for path, value in git.get("files", {}).items()
            if path in code_rels and value in {"DIRTY", "RENAMED"}
        )
        code_untracked = sum(
            1
            for path, value in git.get("files", {}).items()
            if path in code_rels and value == "UNTRACKED"
        )
        if not git.get("available"):
            overall = "UNKNOWN"
        elif docs_dirty or docs_untracked:
            overall = "DIRTY_SOURCES"
        elif docs_freshness == "STALE":
            overall = "DOCS_STALE"
        elif code_freshness == "STALE":
            overall = "CODE_STALE"
        else:
            overall = "FRESH"
        origin = getattr(self, "origin", "MEMORY")
        load_state = getattr(self, "load_state", "MISSING")
        if origin == "SNAPSHOT":
            # A loaded snapshot is only "current" if freshness can be proven.
            if not git.get("available"):
                snapshot_state = "UNVERIFIED"
            else:
                snapshot_state = "FRESH" if docs_freshness == "FRESH" else "STALE"
        else:
            # Memory builds report the *file* fact, independent of git.
            snapshot_state = "INVALID" if load_state == "INVALID" else "MISSING"
        return {
            "origin": origin,
            "snapshot_state": snapshot_state,
            "commit": self.commit,
            "head_commit": self.head_commit,
            "built_at": self.built_at,
            "fingerprint": self.fingerprint,
            "docs_fingerprint": self.fingerprint,
            "code_fingerprint": self.code_fingerprint,
            "docs_freshness": docs_freshness,
            "code_freshness": code_freshness,
            "worktree_state": (
                "UNKNOWN" if not git.get("available") else ("DIRTY" if git.get("files") else "CLEAN")
            ),
            "worktree_signature": docs_signature,
            "docs_signature": docs_signature,
            "code_signature": code_signature,
            "current_code_fingerprint": code_fingerprint,
            "dirty_sources": dirty,
            "untracked_sources": untracked,
            "docs_dirty_sources": docs_dirty,
            "docs_untracked_sources": docs_untracked,
            "code_dirty_sources": code_dirty,
            "code_untracked_sources": code_untracked,
            "freshness": overall,
            "verified_against_sources": (
                origin == "SNAPSHOT" and overall == "FRESH" and not dirty and not untracked
            ),
            "provenance": {
                "git_available": bool(git.get("available")),
                "head_commit": self.head_commit,
                "worktree_state": "UNKNOWN" if not git.get("available") else ("DIRTY" if git.get("files") else "CLEAN"),
                "observed_at": _now(),
            },
        }

    # ── queries ──────────────────────────────────────────────────────
    def coverage(self) -> dict[str, Any]:
        by_category: dict[str, int] = {}
        for doc in self.documents:
            by_category[doc["category"]] = by_category.get(doc["category"], 0) + 1
        reasons: dict[str, int] = {}
        for item in self.excluded:
            reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
        return {
            **self.counts,
            "by_category": dict(sorted(by_category.items())),
            "excluded_reasons": dict(sorted(reasons.items())),
            "commit": self.commit,
            "built_at": self.built_at,
        }

    def search(self, query: str, limit: int = 10, offset: int = 0) -> dict[str, Any]:
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        terms = [t for t in re.split(r"\W+", query.lower()) if t]
        if not terms:
            return {"query": query, "total": 0, "limit": limit, "offset": offset, "items": []}

        matches: list[tuple[int, str, int, dict[str, Any]]] = []
        for doc in self.documents:
            text = doc["content"]
            lowered = text.lower()
            score = 0
            first = None
            for term in terms:
                count = lowered.count(term)
                score += count
                pos = lowered.find(term)
                if pos >= 0 and (first is None or pos < first):
                    first = pos
            if score == 0:
                continue
            for heading in doc.get("headings", []):
                if any(term in heading["title"].lower() for term in terms):
                    score += 5
            if any(term in doc["path"].lower() for term in terms):
                score += 3
            pos = first if first is not None else 0
            line = lowered.count("\n", 0, pos) + 1
            start, end = max(0, pos - 90), min(len(text), pos + 120)
            snippet = " ".join(text[start:end].split())
            matches.append(
                (
                    -score,
                    doc["path"],
                    line,
                    {
                        "path": doc["path"],
                        "category": doc["category"],
                        "heading": _nearest_heading(doc, line),
                        "line": line,
                        "score": score,
                        "snippet": snippet,
                        "sha256": doc["sha256"],
                        "commit": doc["commit"],
                        "provenance": doc.get("provenance", {}),
                        "source_status": "INDEXED",
                        "evidence_level": "DOCUMENT_ONLY",
                    },
                )
            )

        matches.sort(key=lambda item: (item[0], item[1], item[2]))
        total = len(matches)
        page = [m[3] for m in matches[offset : offset + limit]]
        return {"query": query, "total": total, "limit": limit, "offset": offset, "items": page}

    def get_document(self, rel_path: str) -> dict[str, Any]:
        rel = PurePosixPath(rel_path.replace("\\", "/"))
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("path traversal is not allowed")
        normalized = rel.as_posix()
        for doc in self.documents:
            if doc["path"] == normalized:
                path = self.root / normalized
                try:
                    if not path.is_file() or _file_sha256(path) != doc.get("sha256"):
                        raise ValueError(
                            f"document content changed; reindex required: {normalized}"
                        )
                except OSError as exc:
                    raise ValueError(f"document unavailable: {normalized}") from exc
                return doc
        raise KeyError(f"document not indexed: {normalized}")


def _nearest_heading(doc: dict[str, Any], line: int) -> str | None:
    candidate = None
    for heading in doc.get("headings", []):
        if heading["line"] <= line:
            candidate = heading["title"]
        else:
            break
    return candidate


def build_index(
    root: Path | str = Path.cwd(),
    index_path: Path | str | None = None,
    *,
    persist: bool = False,
) -> ProjectMemoryIndex:
    return ProjectMemoryIndex(root, index_path, persist=persist).build()


def get_index(
    root: Path | str = REPO_ROOT,
    index_path: Path | str | None = None,
    *,
    persist: bool = False,
) -> ProjectMemoryIndex:
    """Return a current index, rebuilding only when sources changed.

    Read-only by default: a login-time/read-time caller never writes the
    snapshot.  Persisting requires an explicit ``persist=True``, which only a
    sanctioned writer (a future rebuild entrypoint) may pass.

    Lifecycle: one process-wide cached instance; a cheap fingerprint
    (path/mtime/size) is checked on every call. A snapshot is reused only when
    its root, schema version and fingerprint match; corrupt or foreign
    snapshots are ignored and rebuilt. No background timers or processes.
    """
    root = Path(root).resolve()
    fingerprint = _fingerprint(root)
    git = _git_state(root)
    docs_rels = {
        path.relative_to(root).as_posix() for path in _iter_candidates(root)
    }
    docs_signature = _worktree_signature(git, docs_rels)
    path = Path(index_path) if index_path else default_index_path()
    snapshot_id = _snapshot_identity(path)
    global _CACHE
    with _CACHE_LOCK:
        if (
            _CACHE is not None
            and _CACHE.root == root
            and _CACHE.fingerprint == fingerprint
            and _CACHE.worktree_signature == docs_signature
            and _CACHE.snapshot_identity == snapshot_id
        ):
            return _CACHE
        loaded = ProjectMemoryIndex.load_valid(
            root,
            path,
            expected_fingerprint=fingerprint,
            expected_worktree_signature=docs_signature,
        )
        if loaded is not None:
            loaded.snapshot_identity = snapshot_id
            _CACHE = loaded
            return loaded
        _CACHE = ProjectMemoryIndex(root, path, persist=persist).build()
        # Built here: report *why* there is no usable snapshot.
        _CACHE.origin = "MEMORY"
        _CACHE.load_state = "INVALID" if path.exists() else "MISSING"
        _CACHE.snapshot_identity = _snapshot_identity(path)  # after build/persist
        return _CACHE


def reset_index_cache() -> None:
    """Drop the process-wide cache (tests / explicit refresh)."""
    global _CACHE
    with _CACHE_LOCK:
        _CACHE = None


def search_documents(
    query: str,
    *,
    index: ProjectMemoryIndex,
    limit: int = 10,
    offset: int = 0,
) -> dict[str, Any]:
    return index.search(query, limit=limit, offset=offset)
