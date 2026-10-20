"""Stage B: CLI snapshot writer contract (no DB, no HTTP, no live MCP).

Every test runs against temporary directories.  The CLI is executed as a
subprocess with an explicit environment, so a bug cannot reach the user's
snapshot paths and cannot inherit them from the parent process.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MODULE = "mcp.server.snapshot_writer"


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A tiny git repository with one doc and one source file."""
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    (root / "backend").mkdir()
    (root / "docs" / "a.md").write_text("# A\n\nNeedle doc.\n", encoding="utf-8")
    (root / "backend" / "app.py").write_text(
        "def needle_code():\n    return 'Needle'\n", encoding="utf-8"
    )
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "stageb@example.test")
    _git(root, "config", "user.name", "StageB")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "baseline")
    return root


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    """Explicit environment: default snapshot paths point inside tmp_path."""
    guard = tmp_path / "guard-state"
    prepared = dict(os.environ)
    prepared.pop("PYTHONHOME", None)
    prepared.update(
        {
            "PYTHONPATH": f"{REPO_ROOT}:{REPO_ROOT / 'backend'}",
            "PYTHONDONTWRITEBYTECODE": "1",
            "REALTOROS_MCP_MEMORY_INDEX": str(guard / "docs.json"),
            "REALTOROS_MCP_SOURCE_INDEX": str(guard / "src.json"),
        }
    )
    return prepared


def run_cli(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", MODULE, *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


# ── no implicit writes ─────────────────────────────────────────────────


def test_import_has_no_side_effects(tmp_path: Path, env: dict[str, str]) -> None:
    state = tmp_path / "never" / "state"
    env = dict(env, REALTOROS_MCP_MEMORY_INDEX=str(state / "index.json"))
    result = subprocess.run(
        [sys.executable, "-c", f"import {MODULE}"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert not state.exists()


def test_requires_rebuild_flag(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "state"
    result = run_cli(env, "--root", str(repo), "--state-dir", str(state))
    assert result.returncode == 64
    assert "required" in result.stderr
    assert not state.exists()


def test_dry_run_creates_nothing(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "state"
    result = run_cli(
        env, "--rebuild", "--dry-run", "--root", str(repo), "--state-dir", str(state), "--json"
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert [item["status"] for item in payload["results"]] == ["dry-run", "dry-run"]
    assert not state.exists()


# ── explicit publish ───────────────────────────────────────────────────


def test_rebuild_publishes_docs_only(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "state"
    result = run_cli(env, "--rebuild", "--kind", "docs", "--root", str(repo), "--state-dir", str(state))
    assert result.returncode == 0, result.stderr
    snapshot = state / "index.json"
    assert snapshot.is_file()
    assert not (state / "source-index.json").exists()
    payload = json.loads(snapshot.read_text(encoding="utf-8"))
    assert payload["root"] == str(repo.resolve())
    assert payload["counts"]["included"] == 1
    # the default (guard) paths must never be touched by an explicit --state-dir run
    assert not (tmp_path / "guard-state").exists()


def test_rebuild_all_publishes_both(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "state"
    result = run_cli(env, "--rebuild", "--kind", "all", "--root", str(repo), "--state-dir", str(state))
    assert result.returncode == 0, result.stderr
    assert (state / "index.json").is_file()
    assert (state / "source-index.json").is_file()


def test_source_kind_only(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "state"
    result = run_cli(env, "--rebuild", "--kind", "source", "--root", str(repo), "--state-dir", str(state))
    assert result.returncode == 0, result.stderr
    assert (state / "source-index.json").is_file()
    assert not (state / "index.json").exists()


def test_new_state_dir_is_private(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "private" / "state"
    result = run_cli(env, "--rebuild", "--kind", "docs", "--root", str(repo), "--state-dir", str(state))
    assert result.returncode == 0, result.stderr
    assert state.stat().st_mode & 0o077 == 0
    assert (state / "index.json").stat().st_mode & 0o077 == 0


# ── refusals ───────────────────────────────────────────────────────────


def test_refuses_state_dir_inside_worktree(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    inside = repo / "snapshots"
    result = run_cli(env, "--rebuild", "--kind", "docs", "--root", str(repo), "--state-dir", str(inside))
    assert result.returncode == 2
    assert "worktree" in result.stderr
    assert not (inside / "index.json").exists()


def test_missing_root_is_a_build_failure(tmp_path: Path, env: dict[str, str]) -> None:
    state = tmp_path / "state"
    result = run_cli(
        env, "--rebuild", "--root", str(tmp_path / "absent"), "--state-dir", str(state)
    )
    assert result.returncode == 1
    assert not state.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses directory permissions")
def test_publish_failure_is_nonzero(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "readonly"
    state.mkdir()
    state.chmod(0o500)
    try:
        result = run_cli(env, "--rebuild", "--kind", "docs", "--root", str(repo), "--state-dir", str(state))
        assert result.returncode == 2, result.stdout + result.stderr
        assert list(state.iterdir()) == []
    finally:
        state.chmod(0o700)


def test_unstable_sources_are_refused() -> None:
    """A build whose sources moved must not be published."""
    sys.path.insert(0, str(REPO_ROOT))
    from mcp.server.snapshot_writer import UnstableSources, assert_stable

    class Stale:
        def status(self):
            return {"docs_freshness": "STALE", "provenance": {"git_available": True}}

    class NoGit:
        def status(self):
            return {"docs_freshness": "FRESH", "provenance": {"git_available": False}}

    with pytest.raises(UnstableSources):
        assert_stable(Stale(), "docs")
    with pytest.raises(UnstableSources):
        assert_stable(NoGit(), "docs")


# ── concurrency / temp handling ────────────────────────────────────────


def test_lock_is_exclusive(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "locked"
    state.mkdir()
    lock_path = state / "index.json.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        blocked = run_cli(env, "--rebuild", "--kind", "docs", "--root", str(repo), "--state-dir", str(state))
        assert blocked.returncode == 3, blocked.stdout + blocked.stderr
        assert not (state / "index.json").exists()
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    allowed = run_cli(env, "--rebuild", "--kind", "docs", "--root", str(repo), "--state-dir", str(state))
    assert allowed.returncode == 0, allowed.stderr
    assert (state / "index.json").is_file()


def test_no_temp_files_left_behind(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "state"
    result = run_cli(env, "--rebuild", "--root", str(repo), "--state-dir", str(state))
    assert result.returncode == 0, result.stderr
    leftovers = [path.name for path in state.iterdir() if path.name.endswith(".tmp")]
    assert leftovers == []


def test_temp_names_are_unique(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT))
    from mcp.server.snapshot_writer import _write_temp

    tmp_path.mkdir(exist_ok=True)
    first = _write_temp(tmp_path, "{}")
    second = _write_temp(tmp_path, "{}")
    try:
        assert first != second
        assert first.name.startswith(".snapshot-") and first.name.endswith(".tmp")
    finally:
        first.unlink(missing_ok=True)
        second.unlink(missing_ok=True)


# ── reader side stays read-only ────────────────────────────────────────


def test_retrieval_does_not_publish(tmp_path: Path, repo: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT))
    from mcp.server.memory_index import get_index, reset_index_cache

    state = tmp_path / "read" / "index.json"
    reset_index_cache()
    index = get_index(repo, state)
    assert index.counts["included"] == 1
    assert not state.exists()


def test_output_never_leaks_home_path(tmp_path: Path, env: dict[str, str], repo: Path) -> None:
    state = tmp_path / "state"
    result = run_cli(
        env, "--rebuild", "--kind", "docs", "--root", str(repo), "--state-dir", str(state), "--json"
    )
    assert result.returncode == 0, result.stderr
    assert str(Path.home()) not in result.stdout
    assert str(Path.home()) not in result.stderr
