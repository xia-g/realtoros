"""AST guard: production code must never request a persisting index build.

Stage B policy: exactly **one** production module may persist — the explicit
local CLI writer ``mcp/server/snapshot_writer.py``.  Everything else must use
``persist=False`` (the default).  The allowlist is asserted by set equality, so
a second writer cannot be added silently.

The guard is AST-based on purpose: a substring search would match comments,
docstrings and log strings (``"persist=True"``), and would miss aliased
imports or ``**kwargs`` forwarding.

What is reported as a violation:

* ``persist=True`` keyword passed to any index callable;
* ``persist=<anything that is not the literal False>`` — a name, a call, a
  constant computed elsewhere: the guard refuses to guess;
* ``**mapping`` unpacking into an index call — it may carry ``persist``;
* the same rules applied to aliased imports
  (``from ..memory_index import get_index as rebuild``);
* index constructors ``ProjectMemoryIndex(...)`` / ``SourceIndex(...)``, which
  write through the identical ``.build()`` path.

What is *not* a violation: a call without the keyword (the default is
``persist=False``), ``persist=False``, and any mention of the text inside
comments/docstrings/strings — those are not calls.

Self-check: ``persist`` is keyword-only in the real signatures.  If somebody
makes it positional-or-keyword, ``test_persist_remains_keyword_only`` fails,
because then a positional argument could request a write and this guard would
no longer be complete.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from mcp.server import memory_index, source_index

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Stage B: exactly one sanctioned writer module.
ALLOWED_WRITER_MODULES: frozenset[str] = frozenset({"mcp/server/snapshot_writer.py"})

#: Callables that can reach a snapshot write.
INDEX_CALLABLES = frozenset(
    {
        "get_index",
        "build_index",
        "get_source_index",
        "build_source_index",
        "ProjectMemoryIndex",
        "SourceIndex",
    }
)

#: Production roots that may call the index.
PRODUCTION_ROOTS = ("mcp/server", "backend", "run_mcp.py")

#: Never scanned: tests, caches, vendored environments.
EXCLUDED_DIR_PARTS = frozenset(
    {"tests", "test", "__pycache__", "venv", ".venv", "node_modules", ".git", ".mypy_cache"}
)

INDEX_MODULE_SUFFIXES = ("memory_index", "source_index")

#: The index implementation modules themselves. They may forward a caller's own
#: ``persist`` parameter into the constructor (that is plumbing, not a decision);
#: a literal ``persist=True`` is still a violation there.
FORWARDING_MODULES = frozenset({"mcp/server/memory_index.py", "mcp/server/source_index.py"})


def iter_production_files(root: Path = REPO_ROOT) -> list[Path]:
    """Return every production Python file that could call the index."""
    files: list[Path] = []
    for rel in PRODUCTION_ROOTS:
        base = root / rel
        if base.is_file():
            files.append(base)
            continue
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            relative = path.relative_to(root)
            if EXCLUDED_DIR_PARTS.intersection(relative.parts):
                continue
            files.append(path)
    return files


def _module_label(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _aliased_index_names(tree: ast.AST) -> dict[str, str]:
    """Map local aliases to canonical index callable names.

    ``from ..memory_index import get_index as rebuild`` -> ``{"rebuild": "get_index"}``
    """
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        module = node.module or ""
        if not module.endswith(INDEX_MODULE_SUFFIXES):
            continue
        for alias in node.names:
            if alias.name in INDEX_CALLABLES:
                aliases[alias.asname or alias.name] = alias.name
    return aliases


def _call_name(node: ast.Call, aliases: dict[str, str]) -> str | None:
    func = node.func
    name: str | None = None
    if isinstance(func, ast.Name):
        name = func.id
    elif isinstance(func, ast.Attribute):
        name = func.attr
    if name is None:
        return None
    if name in INDEX_CALLABLES:
        return name
    return aliases.get(name)


def _violation_for_call(node: ast.Call, module_label: str) -> str | None:
    for keyword in node.keywords:
        if keyword.arg is None:
            return "**kwargs unpacking may carry persist"
        if keyword.arg != "persist":
            continue
        value = keyword.value
        if isinstance(value, ast.Constant) and value.value is False:
            continue
        if isinstance(value, ast.Constant) and value.value is True:
            return "persist=True"
        # Plumbing inside the index implementation: forwarding the caller's own
        # ``persist`` parameter to the constructor. The decision still belongs
        # to the caller, which this guard checks. A literal True is *not*
        # covered by this exception.
        if isinstance(value, ast.Name) and value.id == "persist" and module_label in FORWARDING_MODULES:
            continue
        return "persist=<non-literal> cannot be proven False"
    return None


def find_persist_violations(
    source: str, module_label: str, *, allowed: frozenset[str] = ALLOWED_WRITER_MODULES
) -> list[str]:
    """Return human-readable violations found in ``source``."""
    tree = ast.parse(source)
    aliases = _aliased_index_names(tree)
    violations: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node, aliases)
        if name is None:
            continue
        reason = _violation_for_call(node, module_label)
        if reason is None:
            continue
        if module_label in allowed:
            continue
        violations.append(f"{module_label}:{node.lineno}: {name}(...) {reason}")
    return violations


# ── guard on the real production tree ──────────────────────────────────


def test_persist_remains_keyword_only() -> None:
    """The guard is only complete while ``persist`` is keyword-only."""
    for func in (memory_index.get_index, memory_index.build_index):
        param = inspect.signature(func).parameters["persist"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, func
    for func in (source_index.get_source_index, source_index.build_source_index):
        param = inspect.signature(func).parameters["persist"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY, func


def test_get_index_default_is_non_persisting() -> None:
    """Reads must not write: the default is explicit False."""
    param = inspect.signature(memory_index.get_index).parameters["persist"]
    assert param.default is False
    # source index has always been safe; keep it that way.
    assert inspect.signature(source_index.get_source_index).parameters["persist"].default is False


def test_production_tree_has_no_persisting_index_calls() -> None:
    """No production module may request a persisting build in stage A."""
    files = iter_production_files()
    assert len(files) >= 50, f"guard scanned too few files: {len(files)}"
    violations: list[str] = []
    for path in files:
        source = path.read_text(encoding="utf-8", errors="replace")
        if "persist" not in source and "get_index" not in source and "Index(" not in source:
            continue
        violations.extend(find_persist_violations(source, _module_label(path, REPO_ROOT)))
    assert not violations, "persisting index calls in production:\n" + "\n".join(violations)


# ── the guard itself: negative and positive fixtures ───────────────────


def test_guard_rejects_persist_true() -> None:
    source = "def f():\n    return get_index(root, state, persist=True)\n"
    violations = find_persist_violations(source, "prod/mod.py")
    assert len(violations) == 1
    assert "persist=True" in violations[0]


def test_guard_rejects_dynamic_persist_value() -> None:
    source = "def f(flag):\n    return get_index(persist=flag)\n"
    assert find_persist_violations(source, "prod/mod.py"), "dynamic persist must be refused"


def test_guard_rejects_kwargs_unpacking() -> None:
    source = "def f(opts):\n    return get_index(**opts)\n"
    assert find_persist_violations(source, "prod/mod.py"), "**kwargs must be refused"


def test_guard_rejects_index_constructor_persist_true() -> None:
    source = "def f():\n    return ProjectMemoryIndex(root, state, persist=True).build()\n"
    violations = find_persist_violations(source, "prod/mod.py")
    assert violations and "ProjectMemoryIndex" in violations[0]


def test_guard_rejects_aliased_persist_true() -> None:
    source = (
        "from ..memory_index import get_index as rebuild\n"
        "def f():\n"
        "    return rebuild(persist=True)\n"
    )
    violations = find_persist_violations(source, "prod/mod.py")
    assert violations and "get_index" in violations[0]


def test_guard_rejects_source_index_persist_true() -> None:
    source = "def f():\n    return get_source_index(root, persist=True)\n"
    assert find_persist_violations(source, "prod/mod.py")


def test_guard_allows_safe_forms() -> None:
    """Default call, explicit False, and harmless text are all accepted."""
    source = (
        '"""Docstring mentioning persist=True as prose."""\n'
        "# a comment with persist=True must not be a violation\n"
        "MESSAGE = 'persist=True is forbidden in production'\n"
        "def f(root, state):\n"
        "    a = get_index(root, state)\n"
        "    b = build_index(root, state, persist=False)\n"
        "    c = get_source_index(root, persist=False)\n"
        "    return a, b, c\n"
    )
    assert find_persist_violations(source, "prod/mod.py") == []


def test_allowlist_is_exactly_the_writer_module() -> None:
    """Exactly one writer is sanctioned; widening it must be deliberate."""
    assert ALLOWED_WRITER_MODULES == frozenset({"mcp/server/snapshot_writer.py"})


def test_guard_honours_allowlist() -> None:
    """The allowlist is the only way a writer may persist (stage B)."""
    source = "def f():\n    return get_index(persist=True)\n"
    assert find_persist_violations(source, "mcp/server/reindex.py")
    assert find_persist_violations(
        source, "mcp/server/reindex.py", allowed=frozenset({"mcp/server/reindex.py"})
    ) == []


def test_guard_allows_parameter_forwarding_inside_index_modules() -> None:
    """``persist=persist`` plumbing inside memory_index.py is not a decision."""
    source = "def build(root, state, *, persist=False):\n    return ProjectMemoryIndex(root, state, persist=persist).build()\n"
    assert find_persist_violations(source, "mcp/server/memory_index.py") == []
    # ...while a literal True in the same module is still refused.
    literal = "def f():\n    return ProjectMemoryIndex(root, state, persist=True).build()\n"
    assert find_persist_violations(literal, "mcp/server/memory_index.py")


@pytest.mark.parametrize("module_label", ["tests/mcp/test_x.py"])
def test_guard_not_used_for_test_files(module_label: str) -> None:
    """Guard scope is production; test files are excluded from the scan."""
    files = iter_production_files()
    labels = {_module_label(path, REPO_ROOT) for path in files}
    assert module_label not in labels
    assert not any("/tests/" in label for label in labels)
