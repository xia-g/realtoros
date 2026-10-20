"""Explicit, local CLI writer for the MCP snapshot files.

This is the **only** production module allowed to publish a snapshot.  It is a
CLI process, never an MCP tool: nothing here is registered on the stdio or HTTP
tool surface, and importing this module has no side effects (no I/O, no build,
no write).

    python -m mcp.server.snapshot_writer --rebuild [--kind docs|source|all]
                                                 [--root PATH] [--state-dir PATH]
                                                 [--dry-run] [--json] [--actor NAME]

Design notes (Stage B):

* readers stay read-only — ``build_index`` / ``build_source_index`` are called
  with ``persist=False`` and this module publishes the bytes itself, so no
  reader-side code ever writes;
* one writer at a time — ``flock`` on ``<snapshot>.lock``;
* unique temp file per publish (never the shared ``index.json.tmp`` name), so
  two writers cannot interleave into one staging file;
* ``fsync`` the file before ``os.replace`` and the directory afterwards;
* sources must be stable — freshness is re-checked after the build and the
  publish is refused if the worktree moved underneath us;
* never writes inside the worktree, even when asked;
* docs and source snapshots are published independently.  A successful run
  does **not** claim the two files describe one worktree state.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterator

from .memory_index import build_index, default_index_path
from .source_index import build_source_index, default_source_index_path

REPO_ROOT = Path(__file__).resolve().parents[2]

EXIT_OK = 0
EXIT_BUILD = 1
EXIT_PUBLISH = 2
EXIT_LOCKED = 3
EXIT_UNSTABLE = 4
EXIT_USAGE = 64

KINDS = ("docs", "source", "all")
DOCS_FILENAME = "index.json"
SOURCE_FILENAME = "source-index.json"

#: Applied to directories this tool creates; existing directories are untouched.
STATE_DIR_MODE = 0o700
#: Applied to files this tool creates (mkstemp already honours 0600).
STATE_FILE_MODE = 0o600


class WriterError(Exception):
    """Base class for writer failures mapped onto a process exit code."""

    exit_code = EXIT_BUILD

    def __init__(self, message: str, *, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class BuildError(WriterError):
    exit_code = EXIT_BUILD


class PublishError(WriterError):
    exit_code = EXIT_PUBLISH


class LockBusy(WriterError):
    exit_code = EXIT_LOCKED


class UnstableSources(WriterError):
    exit_code = EXIT_UNSTABLE


# ── path handling ──────────────────────────────────────────────────────


def display_path(path: Path) -> str:
    """Repo-relative, or home-masked — never an absolute home path."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        pass
    try:
        return "~/" + resolved.relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return resolved.name


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except ValueError:
        return False
    return True


def _target(kind: str, state_dir: Path | None) -> Path:
    if state_dir is None:
        return default_index_path() if kind == "docs" else default_source_index_path()
    name = DOCS_FILENAME if kind == "docs" else SOURCE_FILENAME
    return state_dir / name


def assert_outside_worktree(target: Path, root: Path) -> None:
    """Refuse to publish into the repository, even when explicitly asked."""
    if _inside(target, root) or _inside(target, REPO_ROOT):
        raise PublishError(
            "refusing to write a snapshot inside the worktree",
            detail=display_path(target),
        )
    if target.exists() and target.is_dir():
        raise PublishError("snapshot target is a directory", detail=display_path(target))


# ── locking / atomic publish ───────────────────────────────────────────


@contextlib.contextmanager
def exclusive_lock(lock_path: Path) -> Iterator[None]:
    """Non-blocking exclusive lock; released by the kernel if we die."""
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, STATE_FILE_MODE)
    except OSError as exc:
        raise PublishError("cannot open lock file", detail=_reason(exc)) from exc
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                raise LockBusy("another writer holds the snapshot lock") from exc
            raise PublishError("cannot acquire snapshot lock", detail=_reason(exc)) from exc
        yield
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _reason(exc: OSError) -> str:
    return exc.strerror or exc.__class__.__name__


def _discard(path: Path) -> None:
    """Remove a temp file *we* created; never touch unknown files."""
    with contextlib.suppress(OSError):
        path.unlink()


def _fsync_dir(directory: Path) -> None:
    """Persist the rename itself. Unsupported on some filesystems — tolerate."""
    flags = getattr(os, "O_DIRECTORY", 0) | os.O_RDONLY
    try:
        fd = os.open(directory, flags)
    except OSError as exc:
        if exc.errno in (errno.EINVAL, errno.ENOTSUP, errno.EACCES):
            return
        raise PublishError("cannot open state directory for fsync", detail=_reason(exc)) from exc
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise PublishError("directory fsync failed", detail=_reason(exc)) from exc
    finally:
        os.close(fd)


def _write_temp(directory: Path, body: str) -> Path:
    """Write ``body`` to a unique temp file in ``directory`` and fsync it."""
    try:
        fd, name = tempfile.mkstemp(dir=directory, prefix=".snapshot-", suffix=".tmp")
    except OSError as exc:
        raise PublishError("cannot create temp file", detail=_reason(exc)) from exc
    tmp_path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
    except OSError as exc:
        _discard(tmp_path)
        raise PublishError("cannot write temp file", detail=_reason(exc)) from exc
    return tmp_path


def publish(path: Path, payload: dict[str, Any]) -> int:
    """Atomically publish ``payload`` as JSON at ``path``; return byte size."""
    directory = path.parent
    try:
        directory.mkdir(mode=STATE_DIR_MODE, parents=True, exist_ok=True)
    except OSError as exc:
        raise PublishError("cannot create state directory", detail=_reason(exc)) from exc

    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2)
    with exclusive_lock(path.with_name(path.name + ".lock")):
        tmp_path = _write_temp(directory, body)
        try:
            os.replace(tmp_path, path)
        except OSError as exc:
            _discard(tmp_path)
            raise PublishError("cannot publish snapshot", detail=_reason(exc)) from exc
        _fsync_dir(directory)
    return len(body.encode("utf-8"))


# ── build / stability ──────────────────────────────────────────────────


def _build(kind: str, root: Path) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    if kind == "docs":
        index = build_index(root, persist=False)
    else:
        index = build_source_index(root, persist=False)
    return index, index.to_dict(), dict(index.counts)


def assert_stable(index: Any, kind: str) -> str:
    """Refuse to publish an index whose sources moved during the build."""
    status = index.status()
    if kind == "docs":
        available = bool((status.get("provenance") or {}).get("git_available"))
        freshness = status.get("docs_freshness")
    else:
        available = bool(status.get("git_available"))
        freshness = status.get("freshness")
    if not available:
        raise UnstableSources("git unavailable: cannot verify sources are stable")
    if freshness != "FRESH":
        raise UnstableSources(f"sources changed during the build ({freshness})")
    return str(status.get("built_at") or "")


# ── CLI ────────────────────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mcp.server.snapshot_writer",
        description=(
            "Rebuild and publish the local MCP snapshot files. "
            "Writes nothing unless --rebuild is passed explicitly. "
            "Never writes inside the worktree."
        ),
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Explicitly perform the rebuild. Without this flag nothing is written.",
    )
    parser.add_argument("--kind", choices=KINDS, default="all", help="Which snapshot(s) to rebuild.")
    parser.add_argument("--root", default=None, metavar="PATH", help="Repository root to index.")
    parser.add_argument(
        "--state-dir",
        default=None,
        metavar="PATH",
        help="Directory for snapshot files (must be outside the worktree).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build and report only: no directory, no file, no lock.",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Machine-readable output.")
    parser.add_argument(
        "--actor",
        default=None,
        metavar="NAME",
        help="Optional operator name recorded in this run's output only.",
    )
    return parser


def run_rebuild(
    *,
    root: Path,
    state_dir: Path | None,
    kind: str,
    dry_run: bool,
    actor: str | None,
) -> dict[str, Any]:
    kinds = ["docs", "source"] if kind == "all" else [kind]
    targets = {name: _target(name, state_dir) for name in kinds}
    for target in targets.values():
        assert_outside_worktree(target, root)

    results: list[dict[str, Any]] = []
    exit_code = EXIT_OK
    started = time.monotonic()
    for name in kinds:
        target = targets[name]
        try:
            index, payload, counts = _build(name, root)
            built_at = assert_stable(index, name)
            written = 0 if dry_run else publish(target, payload)
            results.append(
                {
                    "kind": name,
                    "status": "dry-run" if dry_run else "published",
                    "target": display_path(target),
                    "counts": counts,
                    "bytes": written,
                    "built_at": built_at,
                }
            )
        except WriterError as exc:
            exit_code = exit_code or exc.exit_code
            results.append(
                {
                    "kind": name,
                    "status": "error",
                    "target": display_path(target),
                    "error": exc.message,
                    "detail": exc.detail,
                }
            )
    return {
        "ok": exit_code == EXIT_OK,
        "dry_run": dry_run,
        "root": display_path(root),
        "actor": actor,
        "duration_ms": round((time.monotonic() - started) * 1000, 1),
        "results": results,
        "exit_code": exit_code,
    }


def _emit(report: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return
    mode = "dry-run" if report["dry_run"] else "publish"
    for item in report["results"]:
        if item["status"] == "error":
            detail = f" ({item['detail']})" if item.get("detail") else ""
            print(f"{item['kind']}: ERROR {item['error']}{detail} -> {item['target']}", file=sys.stderr)
            continue
        counts = " ".join(f"{key}={value}" for key, value in sorted(item["counts"].items()))
        print(f"{item['kind']}: {item['status']} [{mode}] {counts} bytes={item['bytes']} -> {item['target']}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.rebuild:
        print(
            "error: --rebuild is required; nothing was written",
            file=sys.stderr,
        )
        return EXIT_USAGE

    root = Path(args.root).expanduser() if args.root else REPO_ROOT
    root = root.resolve()
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else None
    if not root.is_dir():
        print(f"error: root is not a directory: {display_path(root)}", file=sys.stderr)
        return EXIT_BUILD

    try:
        report = run_rebuild(
            root=root,
            state_dir=state_dir,
            kind=args.kind,
            dry_run=args.dry_run,
            actor=args.actor,
        )
    except WriterError as exc:
        detail = f" ({exc.detail})" if exc.detail else ""
        print(f"error: {exc.message}{detail}", file=sys.stderr)
        return exc.exit_code

    _emit(report, as_json=args.as_json)
    return int(report["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
