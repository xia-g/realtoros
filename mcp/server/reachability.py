"""Static, evidence-based API router reachability analysis (P0-C.2 slice 2;
recursive nested registration added in P0-C.9/A1).

This module answers ONE narrow question: does static source evidence link a
given FastAPI route module to the application's router-registration chain?

It deliberately does NOT claim runtime availability. "REACHABLE" means the
static registration chain includes the router; the process may still fail to
start, the route may still 404 at runtime, etc. That is out of scope.

Supported registration pattern (verified in ``backend/main.py`` and
``backend/api/router.py``):

    # backend/api/router.py
    from backend.api.routes.<name> import router as <alias>_router
    ...
    api_router.include_router(<alias>_router, prefix=..., tags=[...])

    # backend/main.py
    app.include_router(api_router)

Nested registration is ALSO supported: a route module may import another
router and register it on its own APIRouter:

    # backend/accounting/tax/api/routes.py
    from backend.accounting.tax.optimize_routes import router as optimize_router
    router = APIRouter(prefix="/tax", ...)
    router.include_router(optimize_router, ...)

Reachability is then a graph walk: a module is REACHABLE when there is a static
registration path from the application root (``api_router`` in the central
router, or a router mounted directly on ``app``) to it, following
"module M registers router imported from module N" edges. Cycles are handled
with a visited-set.

Anything else — conditional registration, dynamically computed router lists,
star-imports, factory-built routers — is reported as ``UNKNOWN`` rather than
guessed.

Evidence paths are always repository-relative; no absolute paths, no source
snippets, no secrets.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# The registration chain this repo uses. Kept explicit so the analysed scope is
# bounded and auditable — not "search the whole tree and hope".
CENTRAL_ROUTER = ROOT / "backend" / "api" / "router.py"
APP_BOOTSTRAP = ROOT / "backend" / "main.py"
APP_ROUTER_VAR = "api_router"
APP_VAR = "app"

REACHABLE = "REACHABLE"
UNREACHABLE = "UNREACHABLE"
UNKNOWN = "UNKNOWN"

# Hard cap on graph walk length — a defensive guard against pathological
# structures. Cycles are already handled by the visited-set; this is belt and
# braces so a huge/deep graph cannot hang the tool.
_MAX_DEPTH = 64


@dataclass
class Reachability:
    """Result of a static reachability assessment for one route module."""

    state: str
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"state": self.state, "evidence": list(self.evidence)}


def _rel(path: Path) -> str:
    """Repository-relative display path; never absolute."""
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return path.name


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None


def _module_to_path(module: str) -> Path | None:
    """Map a dotted ``backend....`` module to its repo-relative file path.

    Only ``backend.*`` modules are supported (the app lives under ``backend/``).
    Returns None when the module is outside that scope.
    """
    if not module.startswith("backend."):
        return None
    candidate = ROOT / (module.replace(".", "/") + ".py")
    if candidate.exists():
        return candidate
    package = ROOT / module.replace(".", "/") / "__init__.py"
    if package.exists():
        return package
    return None


def _path_to_module(path: Path) -> str | None:
    """Inverse of :func:`_module_to_path` for a concrete ``backend/**/*.py`` file.

    Returns the dotted module path (``backend.a.b``) or None if the file is not
    under ``backend/`` / is an ``__init__`` package.
    """
    try:
        rel = path.relative_to(ROOT)
    except ValueError:
        return None
    parts = list(rel.parts)
    if not parts or parts[0] != "backend":
        return None
    if parts[-1] == "__init__.py":
        parts = parts[:-1]
    else:
        parts[-1] = parts[-1][:-3]  # strip .py
    return ".".join(parts)


@dataclass
class _ModuleRouters:
    """Parsed router-registration facts for ONE module."""

    readable: bool
    # alias name -> dotted module it was imported from (for ``*_router`` aliases
    # and unaliased ``router``)
    imported_aliases: dict[str, str] = field(default_factory=dict)
    # alias names passed to ``<x>.include_router(<alias>)`` in this module
    registered_aliases: set[str] = field(default_factory=set)
    # True if any include_router call in this module could not be resolved
    dynamic_rego: bool = False
    # True if this module defines a top-level ``router = APIRouter(...)``
    defines_router: bool = False


def _parse_module(path: Path) -> _ModuleRouters:
    """Parse a single module's router imports + include_router calls."""
    text = _read(path)
    if text is None:
        return _ModuleRouters(readable=False)
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return _ModuleRouters(readable=False)

    facts = _ModuleRouters(readable=True)

    # Top-level ``router = APIRouter(...)`` defines a router module.
    for node in tree.body:
        if isinstance(node, ast.Assign):
            value = node.value
            if (isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Name)
                    and value.func.id == "APIRouter"):
                facts.defines_router = True

    # Imports: ``from <module> import router as <alias>`` (multi-alias aware).
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                if alias.asname and alias.asname.endswith("_router"):
                    facts.imported_aliases[alias.asname] = node.module
                elif alias.name == "router" and alias.asname is None:
                    # ``from x import router`` (unaliased) — local name "router".
                    facts.imported_aliases["router"] = node.module

    # include_router(<alias>) registrations (any ``<something>.include_router``);
    # this covers ``api_router.include_router``, ``app.include_router`` and the
    # nested ``router.include_router`` pattern uniformly.
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not isinstance(func, ast.Attribute) or func.attr != "include_router":
            continue
        if not node.args:
            facts.dynamic_rego = True
            continue
        first = node.args[0]
        if isinstance(first, ast.Name):
            facts.registered_aliases.add(first.id)
        else:
            # e.g. include_router(build_router()) — dynamic, unsupported.
            facts.dynamic_rego = True

    return facts


def _registration_targets(module_path: Path) -> tuple[set[Path], bool]:
    """Given a module, return (target module paths it registers, dynamic?).

    A target is a module whose router this module imports AND registers via some
    ``<x>.include_router(<alias>)`` call in the same module. This is the graph
    edge relation. ``dynamic`` is True when an unresolvable include_router is
    present, making negative proof unsound for this module.
    """
    facts = _parse_module(module_path)
    if not facts.readable:
        return set(), False

    targets: set[Path] = set()
    for alias in facts.registered_aliases:
        mod = facts.imported_aliases.get(alias)
        if mod is None:
            continue
        target = _module_to_path(mod)
        if target is not None:
            targets.add(target)
    return targets, facts.dynamic_rego


def _root_routers() -> tuple[set[Path], bool]:
    """Root nodes of the registration graph + a dynamic flag.

    Roots are:
      * every router registered on ``api_router`` in the central router;
      * every router mounted directly on ``app`` in the app bootstrap.

    ``dynamic`` is True if the central router contains an unresolvable
    include_router, making negative proof over the whole chain unsound.
    """
    roots: set[Path] = set()

    # api_router.include_router(<alias>) in the central router, alias imported
    # in the central router.
    central = _parse_module(CENTRAL_ROUTER)
    central_dynamic = central.dynamic_rego
    for alias in central.registered_aliases:
        mod = central.imported_aliases.get(alias)
        if mod is None:
            continue
        target = _module_to_path(mod)
        if target is not None:
            roots.add(target)

    # app.include_router(<alias>) in the bootstrap.
    bootstrap = _parse_module(APP_BOOTSTRAP)
    for alias in bootstrap.registered_aliases:
        mod = bootstrap.imported_aliases.get(alias)
        if mod is None:
            continue
        target = _module_to_path(mod)
        if target is not None:
            roots.add(target)

    return roots, central_dynamic


def _app_mounts_api_router() -> bool:
    """True if ``backend/main.py`` statically mounts ``api_router`` onto ``app``."""
    facts = _parse_module(APP_BOOTSTRAP)
    # api_router must be a known name in the bootstrap and be registered.
    return APP_ROUTER_VAR in facts.registered_aliases


def _find_path(start_roots: set[Path], target: Path) -> list[Path] | None:
    """BFS over the registration graph; returns a path of modules to ``target``.

    ``start_roots`` lists are iterated in sorted order for deterministic
    evidence. Cycles are handled by the visited-set; depth is capped.
    """
    if target in start_roots:
        return [target]

    from collections import deque

    queue: deque[list[Path]] = deque([[r] for r in sorted(start_roots)])
    visited: set[Path] = set(start_roots)

    while queue:
        path = queue.popleft()
        if len(path) > _MAX_DEPTH:
            continue
        node = path[-1]
        targets, _dynamic = _registration_targets(node)
        for nxt in sorted(targets):
            if nxt in visited:
                continue
            new_path = path + [nxt]
            if nxt == target:
                return new_path
            visited.add(nxt)
            queue.append(new_path)
    return None


def _any_dynamic_in_scope() -> bool:
    """True if any module in the analysed scope has an unresolvable registration.

    Used to decide whether UNREACHABLE is sound: if ANY reachable-scope module
    registers dynamically, we cannot prove absence.
    """
    roots, central_dynamic = _root_routers()
    if central_dynamic:
        return True
    for root in roots:
        _targets, dynamic = _registration_targets(root)
        if dynamic:
            return True
    return False


def assess_router_reachability(router_path: Path) -> Reachability:
    """Assess static reachability of a route module via the registration graph.

    ``router_path`` may be relative to ROOT or absolute. Reachability is proven
    by a graph walk from the application roots (``api_router`` registrations +
    direct ``app`` mounts) through nested ``router.include_router`` edges. If the
    module cannot be linked into that graph, the result is ``UNKNOWN`` or
    ``UNREACHABLE`` — never a guess.
    """
    path = router_path if router_path.is_absolute() else (ROOT / router_path)
    rel = _rel(path)

    # Baseline safety: the file must exist and be readable.
    if not path.exists():
        return Reachability(UNKNOWN, [f"{rel}: source file not found"])

    facts = _parse_module(path)
    if not facts.readable:
        return Reachability(UNKNOWN, [f"{rel}: source unreadable or unparseable"])

    if not facts.defines_router:
        # Not a FastAPI router module we can reason about.
        return Reachability(
            UNKNOWN,
            [f"{rel}: does not define a top-level 'router = APIRouter(...)'"],
        )

    if not _app_mounts_api_router():
        return Reachability(
            UNKNOWN,
            [f"{_rel(APP_BOOTSTRAP)}: static 'app.include_router(api_router)' "
             "not found — registration chain incomplete"],
        )

    roots, central_dynamic = _root_routers()

    if not roots:
        return Reachability(
            UNKNOWN,
            [f"{_rel(CENTRAL_ROUTER)}: no statically resolvable router "
             "registrations found"],
        )

    path_nodes = _find_path(roots, path)
    if path_nodes is None:
        # No static registration path found. UNREACHABLE is only sound when no
        # dynamic/conditional registration exists anywhere in scope.
        if central_dynamic or _any_dynamic_in_scope():
            return Reachability(
                UNKNOWN,
                [f"{rel}: no static registration path found, but the analysed "
                 "scope contains dynamic/conditional registration "
                 "(negative proof unsound)"],
            )
        return Reachability(
            UNREACHABLE,
            [f"{rel}: defines an APIRouter but no static registration path "
             f"reaches it from {_rel(CENTRAL_ROUTER)} / {_rel(APP_BOOTSTRAP)}"],
        )

    # Build bounded evidence: each hop is "module registers router imported from
    # next module". Keep it concise (first hop, last hop, and length).
    chain = [_rel(p) for p in path_nodes]
    evidence: list[str] = []
    if len(chain) == 1:
        evidence.append(f"{chain[0]}: registered directly on the application root")
    else:
        evidence.append(f"registration chain ({len(chain)} modules): "
                        f"{chain[0]} -> {chain[-1]}")
        evidence.append(f"first hop: {chain[0]} registers router from {chain[1]}")
        evidence.append(f"last hop: {chain[-2]} registers router from {chain[-1]}")
    evidence.append(f"{_rel(APP_BOOTSTRAP)}: app.include_router(api_router)")
    return Reachability(REACHABLE, evidence)


def _apirouter_modules() -> list[Path]:
    """All ``backend/**.py`` modules defining a top-level APIRouter.

    Excludes the central aggregator (``backend/api/router.py``) — it defines
    ``api_router`` as the registration *target*, not a route module to be
    registered.
    """
    out: list[Path] = []
    for path in _iter_backend_py():
        if path == CENTRAL_ROUTER:
            continue
        defines, _ = _module_defines_apirouter(path)
        if defines:
            out.append(path)
    return sorted(out)


def _iter_backend_py():
    """Yield ``backend/**.py`` sources, skipping venvs, caches and tests."""
    backend = ROOT / "backend"
    if not backend.is_dir():
        return
    for path in backend.rglob("*.py"):
        parts = set(path.parts)
        if parts & _EXCLUDED_DIR_PARTS:
            continue
        if "tests" in path.relative_to(backend).parts:
            continue
        yield path


_EXCLUDED_DIR_PARTS = {"__pycache__", ".venv", "venv", ".git", "node_modules"}


def _module_defines_apirouter(path: Path) -> tuple[bool, str | None]:
    """Return (defines_router, router_varname) for a route module source.

    ``defines_router`` is True when the module contains a top-level
    ``router = APIRouter(...)`` assignment. ``router_varname`` is that name
    (normally ``\"router\"``), or None.
    """
    text = _read(path)
    if text is None:
        return False, None
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return False, None

    for node in tree.body:
        if isinstance(node, ast.Assign):
            value = node.value
            if (isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Name)
                    and value.func.id == "APIRouter"):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        return True, target.id
            # factory-style: router = make_router()  -> not a plain APIRouter
    return False, None


def _find_route_modules(query: str) -> list[Path]:
    """Locate ``backend/**.py`` files whose filename or stem matches ``query``.

    This is a *name* lookup over the route tree — deliberately independent of
    the docs/config/test search index, which does not cover ``.py`` sources and
    whose match semantics must not be silently redefined.
    """
    q = query.lower()
    found = [
        path for path in _iter_backend_py()
        if q in path.stem.lower() or q in path.name.lower()
    ]
    return sorted(found)


def reachability_for_query(query: str) -> dict:
    """Additive reachability summary for a project query naming a route module.

    Returns ``{"state": ..., "evidence": [...]}`` for the FIRST matching
    ``backend/**.py`` route module, or ``UNKNOWN`` when none is identifiable.
    This never removes or renames the existing search envelope; callers attach
    it alongside. It does not reuse (and therefore cannot distort) the docs
    search contract.
    """
    candidates = _find_route_modules(query)
    if not candidates:
        return Reachability(
            UNKNOWN,
            ["no repository route module matched the query"],
        ).to_dict()

    return assess_router_reachability(candidates[0]).to_dict()


def router_reachability_summary() -> dict:
    """Static reachability for every APIRouter-defining module under backend/.

    Additive project-context signal: what the registration chain statically
    includes, and what it does not. States are the same REACHABLE / UNREACHABLE
    / UNKNOWN tri-state; counts are derived from ``assess_router_reachability``.
    Bounded to the CENTRAL_ROUTER -> APP_BOOTSTRAP chain (plus nested
    registrations); makes no runtime claim.
    """
    reachable: list[str] = []
    unreachable: list[str] = []
    unknown: list[dict] = []

    for path in _apirouter_modules():
        result = assess_router_reachability(path)
        rel = _rel(path)
        if result.state == REACHABLE:
            reachable.append(rel)
        elif result.state == UNREACHABLE:
            unreachable.append(rel)
        else:
            unknown.append({"path": rel, "evidence": result.evidence})

    return {
        "state": (
            REACHABLE if reachable else (UNREACHABLE if unreachable else UNKNOWN)
        ),
        "chain": [_rel(CENTRAL_ROUTER), _rel(APP_BOOTSTRAP)],
        "counts": {
            "reachable": len(reachable),
            "unreachable": len(unreachable),
            "unknown": len(unknown),
        },
        "reachable": reachable,
        "unreachable": unreachable,
        "unknown": unknown,
    }
