"""Safe, provenance-aware source index foundation (P1).

Indexes an explicit allowlist of implementation Python, migration, test and
configuration files.  It never imports or executes indexed code.  The index is
independent of the documentation index and stores its snapshot in a separate
path (``source-index.json``).

No database, network, shell-per-file or repository mutation is performed.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from mcp.server.memory_index import (
    _EXCLUDED_DIR_PARTS,
    _EXCLUDED_NAMES,
    _EXCLUDED_SUFFIXES,
    _file_sha256,
    _git_state,
    _paths_fingerprint,
    _worktree_signature,
)

SOURCE_INDEX_VERSION = 1
SOURCE_MAX_BYTES = 1_000_000
SOURCE_SNIPPET_CHARS = 240
SOURCE_SEARCH_LIMIT = 100
SOURCE_ROOTS = ("backend", "mcp", "tests")
SOURCE_ROOT_FILES = ("alembic.ini", "pyproject.toml")
SOURCE_SUFFIXES = {".py", ".ini", ".toml"}
SOURCE_CONFIG_NAMES = {"config.py", "settings.py", "configuration.py"}

_EVIDENCE = {
    "code": "IMPLEMENTATION_FACT",
    "migration": "SCHEMA_CONTRACT",
    "test": "TEST_SOURCE",
    "config": "CONFIGURATION_CONTRACT",
}
_SECRET_RE = re.compile(
    r"(?i)(-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|\b(SECRET_KEY|API_KEY|ACCESS_TOKEN|CLIENT_SECRET)\b\s*[:=]\s*"
    r"(?:[\"'][^\"']{12,}[\"']|(?!os\.|settings\.|getenv|\$|<)[A-Za-z0-9_\-/+=]{16,})"
    r"|\b(PASSWORD|PASSWD)\b\s*[:=]\s*[\"'][^\"']{8,}[\"']"
    r"|\bDATABASE_URL\b\s*[:=]\s*[\"'][a-z][a-z0-9+.-]*://[^\"']*:[^\"']+@"
    r"|[a-z][a-z0-9+.-]*://[^\s\"']+:[^\s\"']+@)"
)
_CACHE: "SourceIndex | None" = None
_CACHE_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def default_source_index_path() -> Path:
    override = os.environ.get("REALTOROS_MCP_SOURCE_INDEX")
    if override:
        return Path(override).expanduser()
    state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return state / "realtoros" / "mcp-memory" / "source-index.json"


def _snapshot_identity(path: Path) -> tuple[int, int, int] | None:
    """Cheap identity of the snapshot file on disk (inode/size/mtime_ns)."""
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def _iter_source_files(root: Path) -> Iterable[Path]:
    """Walk the real source roots while pruning excluded directories."""
    for base_name in SOURCE_ROOTS:
        base = root / base_name
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [
                name
                for name in dirnames
                if name.lower() not in _EXCLUDED_DIR_PARTS
            ]
            for filename in filenames:
                yield Path(dirpath) / filename
    for name in SOURCE_ROOT_FILES:
        candidate = root / name
        if candidate.is_file():
            yield candidate


def _classify_source(rel: PurePosixPath) -> tuple[bool, str | None, str | None]:
    """Return (allowed, kind, exclusion_reason) without reading content."""
    lowered = [part.lower() for part in rel.parts]
    if any(part in _EXCLUDED_DIR_PARTS for part in lowered):
        return False, None, "excluded directory"
    name = rel.name.lower()
    if name.startswith(".env") or name in _EXCLUDED_NAMES:
        return False, None, "sensitive name"
    if any(name.endswith(suffix) for suffix in _EXCLUDED_SUFFIXES):
        return False, None, "excluded file type"
    if rel.suffix.lower() not in SOURCE_SUFFIXES:
        return False, None, "not an allowed source type"
    if rel.suffix.lower() == ".py" and "migrations" in rel.parts and "versions" in rel.parts:
        return True, "migration", None
    if "tests" in rel.parts:
        return True, "test", None
    if rel.suffix.lower() in {".ini", ".toml"} or name in SOURCE_CONFIG_NAMES:
        return True, "config", None
    return True, "code", None


def _language(rel: PurePosixPath) -> str:
    return {".py": "python", ".ini": "ini", ".toml": "toml"}.get(rel.suffix.lower(), "text")


def _redact_secrets(text: str) -> tuple[str, int]:
    """Quarantine secret-like lines; never return their contents."""
    if "-----BEGIN" in text and "PRIVATE KEY-----" in text:
        return "[REDACTED: private key]\n", 1
    lines = text.splitlines(keepends=True)
    redacted = 0
    for index, line in enumerate(lines):
        if _SECRET_RE.search(line):
            lines[index] = "[REDACTED: secret-like content]\n"
            redacted += 1
    return "".join(lines), redacted


def _parse_python(text: str, rel: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """Parse with AST only; never import or execute the file."""
    try:
        tree = ast.parse(text, filename=rel)
    except (SyntaxError, ValueError) as exc:
        line = getattr(exc, "lineno", None)
        detail = f"SyntaxError: line {line}" if line else "SyntaxError"
        return [], [], detail

    symbols: list[dict[str, Any]] = [
        {"kind": "module", "name": rel[:-3].replace("/", "."), "qualname": rel, "line_start": 1, "line_end": len(text.splitlines()) or 1}
    ]
    imports: list[dict[str, Any]] = []

    def _add(node: ast.AST, kind: str, qualname: str) -> None:
        decorators = []
        for decorator in getattr(node, "decorator_list", []):
            try:
                rendered = ast.unparse(decorator)
            except Exception:
                rendered = type(decorator).__name__
            decorators.append(rendered[:160])
        symbols.append(
            {
                "kind": kind,
                "name": getattr(node, "name", qualname.rsplit(".", 1)[-1]),
                "qualname": qualname,
                "line_start": getattr(node, "lineno", 1),
                "line_end": getattr(node, "end_lineno", getattr(node, "lineno", 1)),
                "decorators": decorators,
            }
        )

    class _Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.stack: list[str] = []

        def _visit_def(self, node: ast.AST, kind: str) -> None:
            name = getattr(node, "name", "")
            qualname = ".".join([*self.stack, name]) if self.stack else name
            _add(node, kind, qualname)
            self.stack.append(name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self._visit_def(node, "class")

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._visit_def(node, "function")

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self._visit_def(node, "function")

        def visit_Import(self, node: ast.Import) -> None:
            for alias in node.names:
                imports.append({"module": alias.name, "name": alias.asname or alias.name, "line": node.lineno})
            self.generic_visit(node)

        def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
            module = node.module or ""
            for alias in node.names:
                imports.append({"module": module, "name": alias.asname or alias.name, "line": node.lineno})
            self.generic_visit(node)

    _Visitor().visit(tree)
    symbols.sort(key=lambda item: (item["line_start"], item["qualname"]))
    return symbols, imports, None


def _source_candidates(root: Path) -> list[Path]:
    return list(_iter_source_files(root))


def _source_fingerprint(root: Path, candidates: Iterable[Path] | None = None) -> str:
    paths = list(candidates) if candidates is not None else _source_candidates(root)
    return _paths_fingerprint(root, paths)


class SourceIndex:
    """Build, persist, search and retrieve the implementation source index."""

    def __init__(
        self,
        root: Path | str,
        index_path: Path | str | None = None,
        *,
        persist: bool = False,
    ) -> None:
        self.root = Path(root).resolve()
        self.index_path = Path(index_path) if index_path else default_source_index_path()
        self.persist = persist
        #: Where this instance came from: "SNAPSHOT" (loaded from disk) or "MEMORY" (built here).
        self.origin: str = "MEMORY"
        #: Why it is in memory: "MISSING" (no file), "INVALID" (file rejected), "LOADED".
        self.load_state: str = "MISSING"
        #: Identity of the snapshot file this instance corresponds to.
        self.snapshot_identity: tuple[int, int, int] | None = None
        self.records: list[dict[str, Any]] = []
        self.excluded: list[dict[str, str]] = []
        self.errors: list[dict[str, str]] = []
        self.fingerprint: str | None = None
        self.worktree_signature: str = "UNKNOWN"
        self.head_commit: str | None = None
        self.git_available: bool = False
        self.built_at: str | None = None
        self.counts: dict[str, Any] = {}

    def build(self) -> "SourceIndex":
        candidates = _source_candidates(self.root)
        rels = {path.relative_to(self.root).as_posix() for path in candidates}
        git = _git_state(self.root)
        head = git.get("head") if git.get("available") else None
        fingerprint = _source_fingerprint(self.root, candidates)
        worktree_signature = _worktree_signature(git, rels)

        previous: dict[str, dict[str, Any]] = {}
        if self.index_path.exists():
            try:
                data = json.loads(self.index_path.read_text(encoding="utf-8"))
                previous = {r["path"]: r for r in data.get("records", [])}
            except (OSError, ValueError, KeyError):
                previous = {}

        discovered = eligible = 0
        records: list[dict[str, Any]] = []
        excluded: list[dict[str, str]] = []
        errors: list[dict[str, str]] = []
        seen: set[str] = set()
        observed_at = _now()

        for path in candidates:
            rel = path.relative_to(self.root).as_posix()
            if rel in seen:
                continue
            seen.add(rel)
            discovered += 1
            allowed, kind, reason = _classify_source(PurePosixPath(rel))
            if not allowed:
                excluded.append({"path": rel, "reason": reason or "not allowed"})
                continue
            try:
                raw = path.read_bytes()
            except OSError as exc:
                eligible += 1
                errors.append({"path": rel, "phase": "read", "error": type(exc).__name__})
                continue
            if len(raw) > SOURCE_MAX_BYTES:
                errors.append({"path": rel, "phase": "read", "error": "file too large"})
                eligible += 1
                continue
            if b"\x00" in raw[:4096]:
                excluded.append({"path": rel, "reason": "binary content"})
                continue
            text = raw.decode("utf-8", errors="replace")
            redacted_text, secret_redactions = _redact_secrets(text)

            eligible += 1
            state = "UNKNOWN" if not git.get("available") else git.get("files", {}).get(rel, "HEAD")
            dirty = state in {"DIRTY", "UNTRACKED", "RENAMED"}
            provenance = {
                "state": state,
                "dirty": dirty,
                "untracked": state == "UNTRACKED",
                "head_commit": head if state == "HEAD" else None,
                "git_available": bool(git.get("available")),
                "observed_at": observed_at,
            }
            symbols: list[dict[str, Any]] = []
            imports: list[dict[str, Any]] = []
            parse_error = None
            if rel.endswith(".py"):
                symbols, imports, parse_error = _parse_python(text, rel)
                if parse_error:
                    errors.append({"path": rel, "phase": "parse", "error": parse_error})
                    continue

            record = {
                "path": rel,
                "kind": kind,
                "language": _language(PurePosixPath(rel)),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "size": len(raw),
                "lines": len(text.splitlines()),
                "indexed_at": _now(),
                "commit": head if state == "HEAD" else None,
                "provenance": provenance,
                "parse_status": "not_applicable" if not rel.endswith(".py") else "ok",
                "security_status": "REDACTED" if secret_redactions else "CLEAN",
                "secret_redactions": secret_redactions,
                "symbols": symbols,
                "imports": imports,
                "evidence_level": _EVIDENCE[kind or "code"],
                "content": redacted_text,
            }
            old = previous.get(rel)
            if old and old.get("sha256") == record["sha256"]:
                record["indexed_at"] = old.get("indexed_at", record["indexed_at"])
            records.append(record)

        records.sort(key=lambda item: item["path"])
        excluded.sort(key=lambda item: item["path"])
        errors.sort(key=lambda item: (item["path"], item.get("phase", "")))
        self.records = records
        self.excluded = excluded
        self.errors = errors
        self.fingerprint = fingerprint
        self.worktree_signature = worktree_signature
        self.head_commit = head
        self.git_available = bool(git.get("available"))
        self.built_at = _now()
        reasons: dict[str, int] = {}
        for item in excluded:
            reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
        self.counts = {
            "discovered": discovered,
            "eligible": eligible,
            "indexed": len(records),
            "excluded": len(excluded),
            "errors": len(errors),
            "parse_errors": sum(1 for item in errors if item.get("phase") == "parse"),
            "read_errors": sum(1 for item in errors if item.get("phase") == "read"),
            "redacted": sum(1 for record in records if record.get("security_status") == "REDACTED"),
            "secret_redactions": sum(int(record.get("secret_redactions", 0)) for record in records),
            "by_kind": {
                kind: sum(1 for record in records if record["kind"] == kind)
                for kind in ("code", "migration", "test", "config")
            },
            "excluded_reasons": dict(sorted(reasons.items())),
        }
        if self.persist:
            try:
                self.save()
            except OSError:
                pass
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": SOURCE_INDEX_VERSION,
            "root": str(self.root),
            "fingerprint": self.fingerprint,
            "worktree_signature": self.worktree_signature,
            "head_commit": self.head_commit,
            "git_available": self.git_available,
            "built_at": self.built_at,
            "counts": self.counts,
            "records": self.records,
            "excluded": self.excluded,
            "errors": self.errors,
        }

    def save(self) -> Path:
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.index_path.with_suffix(self.index_path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")
        tmp.replace(self.index_path)
        return self.index_path

    @classmethod
    def load_valid(
        cls,
        root: Path | str,
        index_path: Path | str | None = None,
        *,
        expected_fingerprint: str | None = None,
        expected_worktree_signature: str | None = None,
    ) -> "SourceIndex | None":
        index = cls(root, index_path)
        try:
            data = json.loads(index.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if data.get("version") != SOURCE_INDEX_VERSION:
            return None
        if Path(str(data.get("root", ""))).resolve() != index.root:
            return None
        if expected_fingerprint and data.get("fingerprint") != expected_fingerprint:
            return None
        if expected_worktree_signature and data.get("worktree_signature") != expected_worktree_signature:
            return None
        records = list(data.get("records", []))
        for record in records:
            path = index.root / str(record.get("path", ""))
            try:
                if not path.is_file() or _file_sha256(path) != record.get("sha256"):
                    return None
            except OSError:
                return None
        index.records = records
        index.excluded = list(data.get("excluded", []))
        index.errors = list(data.get("errors", []))
        index.fingerprint = data.get("fingerprint")
        index.worktree_signature = data.get("worktree_signature", "UNKNOWN")
        index.head_commit = data.get("head_commit")
        index.git_available = bool(data.get("git_available"))
        index.built_at = data.get("built_at")
        index.counts = dict(data.get("counts", {}))
        index.origin = "SNAPSHOT"
        index.load_state = "LOADED"
        return index

    def status(self) -> dict[str, Any]:
        candidates = _source_candidates(self.root)
        rels = {path.relative_to(self.root).as_posix() for path in candidates}
        git = _git_state(self.root)
        fingerprint = _source_fingerprint(self.root, candidates)
        signature = _worktree_signature(git, rels)
        freshness = (
            "UNKNOWN"
            if not git.get("available")
            else ("FRESH" if self.fingerprint == fingerprint and self.worktree_signature == signature else "STALE")
        )
        dirty = sum(1 for value in git.get("files", {}).values() if value in {"DIRTY", "RENAMED"})
        untracked = sum(1 for value in git.get("files", {}).values() if value == "UNTRACKED")
        origin = getattr(self, "origin", "MEMORY")
        load_state = getattr(self, "load_state", "MISSING")
        if origin == "SNAPSHOT":
            if not git.get("available"):
                snapshot_state = "UNVERIFIED"
            else:
                snapshot_state = "FRESH" if freshness == "FRESH" else "STALE"
        else:
            snapshot_state = "INVALID" if load_state == "INVALID" else "MISSING"
        return {
            "origin": origin,
            "snapshot_state": snapshot_state,
            "head_commit": self.head_commit,
            "built_at": self.built_at,
            "fingerprint": self.fingerprint,
            "current_fingerprint": fingerprint,
            "worktree_signature": signature,
            "freshness": freshness,
            "verified_against_sources": (
                origin == "SNAPSHOT" and freshness == "FRESH" and not dirty and not untracked
            ),
            "worktree_state": "UNKNOWN" if not git.get("available") else ("DIRTY" if git.get("files") else "CLEAN"),
            "dirty_sources": dirty,
            "untracked_sources": untracked,
            "git_available": bool(git.get("available")),
        }

    def search(
        self,
        query: str,
        limit: int = 10,
        offset: int = 0,
        kinds: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), SOURCE_SEARCH_LIMIT))
        offset = max(0, int(offset))
        allowed_kinds = set(kinds) if kinds is not None else None
        terms = [term for term in re.split(r"\W+", query.lower()) if term]
        if not terms:
            return {"query": query, "total": 0, "limit": limit, "offset": offset, "items": []}
        matches: list[tuple[int, str, int, dict[str, Any]]] = []
        for record in self.records:
            if allowed_kinds is not None and record["kind"] not in allowed_kinds:
                continue
            text = record["content"]
            lowered = text.lower()
            score = sum(lowered.count(term) for term in terms)
            if not score:
                continue
            path = self.root / record["path"]
            try:
                if not path.is_file() or _file_sha256(path) != record["sha256"]:
                    continue
            except OSError:
                continue
            for symbol in record.get("symbols", []):
                if any(term in symbol["qualname"].lower() for term in terms):
                    score += 5
            if any(term in record["path"].lower() for term in terms):
                score += 3
            first = min((pos for term in terms if (pos := lowered.find(term)) >= 0), default=0)
            line = lowered.count("\n", 0, first) + 1
            enclosing = [
                symbol
                for symbol in record.get("symbols", [])
                if symbol["line_start"] <= line <= symbol["line_end"]
            ]
            enclosing.sort(
                key=lambda symbol: (
                    symbol["kind"] == "module",
                    symbol["line_end"] - symbol["line_start"],
                    symbol["line_start"],
                )
            )
            symbol_name = enclosing[0]["qualname"] if enclosing else None
            symbol_start = enclosing[0]["line_start"] if enclosing else None
            symbol_end = enclosing[0]["line_end"] if enclosing else None
            snippet = " ".join(text[max(0, first - 90) : first + SOURCE_SNIPPET_CHARS].split())
            matches.append(
                (
                    -score,
                    record["path"],
                    line,
                    {
                        "path": record["path"],
                        "kind": record["kind"],
                        "language": record["language"],
                        "line": line,
                        "score": score,
                        "snippet": snippet,
                        "symbol": symbol_name,
                        "symbol_line_start": symbol_start,
                        "symbol_line_end": symbol_end,
                        "sha256": record["sha256"],
                        "commit": record["commit"],
                        "provenance": record["provenance"],
                        "security_status": record.get("security_status", "CLEAN"),
                        "evidence_level": record["evidence_level"],
                    },
                )
            )
        matches.sort(key=lambda item: (item[0], item[1], item[2]))
        total = len(matches)
        return {"query": query, "total": total, "limit": limit, "offset": offset, "items": [item[3] for item in matches[offset : offset + limit]]}

    def get_source(self, rel_path: str) -> dict[str, Any]:
        rel = PurePosixPath(rel_path.replace("\\", "/"))
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("path traversal is not allowed")
        normalized = rel.as_posix()
        for record in self.records:
            if record["path"] == normalized:
                path = self.root / normalized
                try:
                    if not path.is_file() or _file_sha256(path) != record["sha256"]:
                        raise ValueError(f"source content changed; reindex required: {normalized}")
                except OSError as exc:
                    raise ValueError(f"source unavailable: {normalized}") from exc
                return record
        raise KeyError(f"source not indexed: {normalized}")


def build_source_index(
    root: Path | str = Path.cwd(),
    index_path: Path | str | None = None,
    *,
    persist: bool = False,
) -> SourceIndex:
    return SourceIndex(root, index_path, persist=persist).build()


def get_source_index(
    root: Path | str,
    index_path: Path | str | None = None,
    *,
    persist: bool = False,
) -> SourceIndex:
    """Return a source index; normal reads are memory-only unless persist=True."""
    root = Path(root).resolve()
    candidates = _source_candidates(root)
    rels = {path.relative_to(root).as_posix() for path in candidates}
    git = _git_state(root)
    fingerprint = _source_fingerprint(root, candidates)
    signature = _worktree_signature(git, rels)
    path = Path(index_path) if index_path else default_source_index_path()
    snapshot_id = _snapshot_identity(path)
    global _CACHE
    with _CACHE_LOCK:
        if (
            _CACHE is not None
            and _CACHE.root == root
            and _CACHE.fingerprint == fingerprint
            and _CACHE.worktree_signature == signature
            and _CACHE.snapshot_identity == snapshot_id
        ):
            if persist and not _CACHE.index_path.exists():
                try:
                    _CACHE.save()
                    _CACHE.snapshot_identity = _snapshot_identity(path)
                except OSError:
                    pass
            return _CACHE
        loaded = SourceIndex.load_valid(
            root,
            path,
            expected_fingerprint=fingerprint,
            expected_worktree_signature=signature,
        )
        if loaded is not None:
            loaded.snapshot_identity = snapshot_id
            _CACHE = loaded
            return loaded
        _CACHE = SourceIndex(root, path, persist=persist).build()
        # Built here: report *why* there is no usable snapshot.
        _CACHE.origin = "MEMORY"
        _CACHE.load_state = "INVALID" if path.exists() else "MISSING"
        _CACHE.snapshot_identity = _snapshot_identity(path)  # after build/persist
        return _CACHE


def reset_source_index_cache() -> None:
    global _CACHE
    with _CACHE_LOCK:
        _CACHE = None
