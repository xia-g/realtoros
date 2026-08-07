"""P6c — legacy ``sla-overdue-checker`` retirement: dual-scan guard + rollout flags.

Proves the P6c retirement decision (``docs/epics/program-b/b5-business-automation/
p6-sla-audit.md`` §11):

- the DEPRECATED legacy checker is NOT registered by default (both flags OFF)
  — the P6b system SLA scan (``automation_schedules`` → S5 → S6 →
  ``SLAOverdueScanHandler``) is the SINGLE breach-scan trigger;
- it CAN be re-enabled by the explicit rollback flag
  (``AUTOMATION_LEGACY_SLA_CHECKER_ENABLED``) ONLY while the new scan is OFF;
- NO dual scanning at ANY flag combination — the guard returns False whenever
  the scan flag is ON, even if the legacy flag is also ON (the new scan is
  authoritative whenever its flag is on);
- with the scan flag OFF the legacy path is not needed (both inert — R5 stays
  open until the scan is enabled; documented in the audit doc);
- the production registration in ``main.py`` is guarded (AST) and the task is
  NOT present in the scheduler registry after a plain import (registration only
  happens in the lifespan, behind the guard);
- config defaults are safe (``AUTOMATION_LEGACY_SLA_CHECKER_ENABLED=False``);
- ``import main`` stays safe (composition root untouched by the retirement).

Run: ``PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q``
"""

from __future__ import annotations

import ast
import importlib
import sys
from pathlib import Path

from backend.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[4]
MAIN_PY = REPO_ROOT / "backend" / "main.py"


def _ensure_import_paths() -> None:
    """Make ``main`` (backend/main.py) importable — S8d §11 convention."""
    for p in (str(REPO_ROOT), str(REPO_ROOT / "backend")):
        if p not in sys.path:
            sys.path.insert(0, p)


def _import_main():
    _ensure_import_paths()
    return importlib.import_module("main")


def _guard(*, legacy: bool, scan: bool) -> bool:
    """Evaluate the production dual-scan guard (lazy import of main)."""
    main = _import_main()
    return main.legacy_sla_checker_registration_enabled(
        legacy_checker_enabled=legacy, sla_scan_enabled=scan
    )


# ---------------------------------------------------------------------------
# 1. Dual-scan guard — the full 2x2 rollout matrix (P6c §11)
# ---------------------------------------------------------------------------


class TestDualScanGuardMatrix:
    def test_default_both_off_legacy_not_registered(self) -> None:
        """Default after retirement: legacy OFF + scan OFF → no registration.

        The legacy path is inert; the new scan is also OFF (its canonical row
        bootstraps INACTIVE — P6b test) → R5 stays open until the scan flag is
        turned on (documented, no silent change of behavior).
        """
        assert _guard(legacy=False, scan=False) is False

    def test_rollback_legacy_on_scan_off_registers(self) -> None:
        """Rollback path: legacy flag ON + scan OFF → the deprecated checker
        registers (exactly the pre-retirement behavior)."""
        assert _guard(legacy=True, scan=False) is True

    def test_new_path_only_scan_on_legacy_off(self) -> None:
        """New path owns the cadence: scan ON + legacy OFF → no legacy
        registration (the P6b scan is the single trigger)."""
        assert _guard(legacy=False, scan=True) is False

    def test_no_dual_scan_legacy_on_scan_on(self) -> None:
        """Guard: legacy ON + scan ON → legacy is NOT registered.

        Never both scanners active at ANY flag combination — the new scan is
        authoritative whenever its flag is on.
        """
        assert _guard(legacy=True, scan=True) is False

    def test_matrix_is_exhaustive_no_other_combinations(self) -> None:
        """The 2x2 matrix has exactly one enabling cell (rollback), and the
        guard is a pure boolean function of the two flags."""
        main = _import_main()
        fn = main.legacy_sla_checker_registration_enabled
        expected = {(False, False): False, (True, False): True,
                    (False, True): False, (True, True): False}
        for legacy in (False, True):
            for scan in (False, True):
                assert fn(legacy_checker_enabled=legacy, sla_scan_enabled=scan) is expected[(legacy, scan)]


# ---------------------------------------------------------------------------
# 2. Config defaults (plan §15 — safe defaults)
# ---------------------------------------------------------------------------


class TestConfigFlags:
    def test_legacy_flag_default_off(self) -> None:
        """AUTOMATION_LEGACY_SLA_CHECKER_ENABLED defaults OFF (retired)."""
        s = Settings(_env_file=None, SECRET_KEY="test", AI_CHATGPT_API_KEY="test")
        assert s.AUTOMATION_LEGACY_SLA_CHECKER_ENABLED is False

    def test_scan_flag_default_off(self) -> None:
        """AUTOMATION_SLA_SCAN_ENABLED stays OFF (P6b — dependency-matrix
        gated; the canonical row bootstraps INACTIVE until the S5/S6 matrix is
        on)."""
        s = Settings(_env_file=None, SECRET_KEY="test", AI_CHATGPT_API_KEY="test")
        assert s.AUTOMATION_SLA_SCAN_ENABLED is False

    def test_legacy_flag_declared_in_config_source(self) -> None:
        """The flag is a real config.py declaration with the P6c doc comment
        (guards against the retirement being reverted by deletion)."""
        src = (REPO_ROOT / "backend" / "config.py").read_text()
        assert "AUTOMATION_LEGACY_SLA_CHECKER_ENABLED: bool = False" in src
        assert "P6c" in src


# ---------------------------------------------------------------------------
# 3. Registration-level guarantees (composition root)
# ---------------------------------------------------------------------------


class TestRegistration:
    def test_registry_empty_after_plain_import(self) -> None:
        """``import main`` alone NEVER registers the legacy checker.

        Registration happens only inside the lifespan, behind the dual-scan
        guard — so a plain import (the composition root) leaves the scheduler
        registry free of the deprecated task.
        """
        _import_main()
        from backend.core.scheduler import _TASK_REGISTRY

        assert "sla-overdue-checker" not in _TASK_REGISTRY

    def test_app_import_safe(self) -> None:
        """``import main`` stays safe with the retirement wired (S8d §11
        regression guard)."""
        module = _import_main()
        assert module is not None
        assert hasattr(module, "app")


# ---------------------------------------------------------------------------
# 4. AST guard — the production registration stays behind the flag check
# ---------------------------------------------------------------------------


class TestAstRegistrationGuard:
    def _tree_with_parents(self) -> tuple[ast.Module, dict[ast.AST, ast.AST]]:
        tree = ast.parse(MAIN_PY.read_text())
        parents: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                parents[child] = parent
        return tree, parents

    def _registration_calls(self, tree: ast.Module) -> list[ast.Call]:
        calls: list[ast.Call] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "register_task" and node.args:
                    first = node.args[0]
                    if isinstance(first, ast.Constant) and first.value == "sla-overdue-checker":
                        calls.append(node)
        return calls

    def _enclosing_guard_if(
        self, call: ast.Call, parents: dict[ast.AST, ast.AST]
    ) -> ast.If | None:
        """Nearest enclosing ``if`` statement above the registration call."""
        node: ast.AST = call
        while node in parents:
            parent = parents[node]
            if isinstance(parent, ast.If):
                return parent
            node = parent
        return None

    def test_registration_is_guarded(self) -> None:
        """The ``sla-overdue-checker`` registration must sit inside an ``if``
        whose condition references the P6c dual-scan guard — a regression
        guard against someone unguarding the retirement."""
        tree, parents = self._tree_with_parents()
        calls = self._registration_calls(tree)
        assert len(calls) == 1, f"expected exactly one registration call, got {len(calls)}"
        guard_if = self._enclosing_guard_if(calls[0], parents)
        assert guard_if is not None, "registration is NOT inside an if — legacy checker would always register"
        cond = ast.dump(guard_if.test)
        assert "legacy_sla_checker_registration_enabled" in cond or "AUTOMATION_LEGACY_SLA_CHECKER_ENABLED" in cond

    def test_lifespan_uses_guard_helper(self) -> None:
        """The lifespan calls the pure guard helper with BOTH settings flags
        (the helper is the single source of the retirement decision)."""
        src = MAIN_PY.read_text()
        assert "legacy_sla_checker_registration_enabled(" in src
        assert "settings.AUTOMATION_LEGACY_SLA_CHECKER_ENABLED" in src
        assert "settings.AUTOMATION_SLA_SCAN_ENABLED" in src


# ---------------------------------------------------------------------------
# 5. Sanity — the guard helper stays a pure boolean function
# ---------------------------------------------------------------------------


def test_guard_helper_is_pure_and_documented() -> None:
    main = _import_main()
    fn = main.legacy_sla_checker_registration_enabled
    assert fn.__doc__ and "No dual scanning at ANY flag combination" in fn.__doc__
    # No side effects: calling it never touches the scheduler registry.
    from backend.core.scheduler import _TASK_REGISTRY

    before = dict(_TASK_REGISTRY)
    _ = fn(legacy_checker_enabled=True, sla_scan_enabled=False)
    assert dict(_TASK_REGISTRY) == before
