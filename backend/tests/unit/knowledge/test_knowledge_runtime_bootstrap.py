"""Knowledge Runtime bootstrap wiring tests (Branch B — MCP closeout).

Blocker A fix (2026-10-17): backend/main.py must successfully construct
app.state.integrator from the canonical services/accounting_binding
components (PostgreSQLKnowledgeRevisionRepository + PostgreSQLProjectionStore
+ KnowledgeRuntimeIntegrator), all taking a psycopg2 DSN (sync protocol).

Static/import-level verification only — no live service, no DB writes.
"""

from __future__ import annotations

import ast
import inspect
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
AB_ROOT = REPO_ROOT / "services" / "accounting_binding"
MAIN_PY = REPO_ROOT / "backend" / "main.py"


def _ab_path_first() -> None:
    """Mirror main.py's bootstrap: accounting_binding root first."""
    if str(AB_ROOT) not in sys.path:
        sys.path.insert(0, str(AB_ROOT))


class TestBootstrapImportsResolve:
    """The exact import chain from backend/main.py bootstrap resolves."""

    def test_all_three_bootstrap_imports_resolve(self):
        _ab_path_first()
        from infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import (
            PostgreSQLKnowledgeRevisionRepository,
        )
        from infrastructure.knowledge_persistence.postgresql_projection_store import (
            PostgreSQLProjectionStore,
        )
        from application.knowledge_persistence.integrator import (
            KnowledgeRuntimeIntegrator,
        )

        assert PostgreSQLKnowledgeRevisionRepository is not None
        assert PostgreSQLProjectionStore is not None
        assert KnowledgeRuntimeIntegrator is not None

    def test_repo_and_store_accept_dsn_kwarg(self):
        """Constructor signatures accept dsn= (matches main.py call sites)."""
        _ab_path_first()
        from infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import (
            PostgreSQLKnowledgeRevisionRepository,
        )
        from infrastructure.knowledge_persistence.postgresql_projection_store import (
            PostgreSQLProjectionStore,
        )

        repo_params = inspect.signature(
            PostgreSQLKnowledgeRevisionRepository.__init__
        ).parameters
        store_params = inspect.signature(
            PostgreSQLProjectionStore.__init__
        ).parameters

        assert "dsn" in repo_params
        assert "dsn" in store_params

    def test_integrator_accepts_sync_repos(self):
        """KnowledgeRuntimeIntegrator(revision_repository=…, projection_store=…)."""
        _ab_path_first()
        from application.knowledge_persistence.integrator import (
            KnowledgeRuntimeIntegrator,
        )

        params = inspect.signature(KnowledgeRuntimeIntegrator.__init__).parameters
        assert "revision_repository" in params
        assert "projection_store" in params


class TestAutoCreateDisabled:
    def test_config_default_is_false(self):
        from backend.config import Settings

        field = Settings.model_fields["KNOWLEDGE_RUNTIME_AUTO_CREATE_TABLES"]
        assert field.default is False

    def test_adapters_do_not_connect_when_disabled(self, monkeypatch):
        _ab_path_first()
        from infrastructure.knowledge_persistence import postgresql_knowledge_revision_repository as repo_mod
        from infrastructure.knowledge_persistence import postgresql_projection_store as store_mod

        def _unexpected_connect(*args, **kwargs):
            raise AssertionError("constructor attempted a database connection")

        monkeypatch.setattr(repo_mod.psycopg2, "connect", _unexpected_connect)
        monkeypatch.setattr(store_mod.psycopg2, "connect", _unexpected_connect)

        dsn = "postgresql://invalid:invalid@127.0.0.1:1/none"
        repo_mod.PostgreSQLKnowledgeRevisionRepository(
            dsn=dsn, auto_create_table=False
        )
        store_mod.PostgreSQLProjectionStore(
            dsn=dsn, auto_create_table=False
        )


class TestBootstrapSourceContract:
    """Static checks on backend/main.py bootstrap block."""

    def _bootstrap_source(self) -> str:
        src = MAIN_PY.read_text(encoding="utf-8")
        marker = "Knowledge Runtime Bootstrap"
        start = src.index(marker)
        end = src.index("Run startup health check", start)
        return src[start:end]

    def test_main_py_extends_sys_path_with_accounting_binding(self):
        """bootstrap обязан добавить services/accounting_binding в sys.path."""
        block = self._bootstrap_source()
        assert "accounting_binding" in block
        assert "sys.path.insert" in block

    def test_main_py_no_backend_prefix_in_bootstrap_imports(self):
        """Импорты bootstrap — accounting_binding layout (без backend.-префикса)."""
        block = self._bootstrap_source()
        assert "from infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository" in block
        assert "from infrastructure.knowledge_persistence.postgresql_projection_store" in block
        assert "from application.knowledge_persistence.integrator" in block
        # not the shadowed backend layout
        assert "from backend.infrastructure.knowledge_persistence.postgresql_projection_store" not in block

    def test_main_py_constructs_with_dsn(self):
        """dsn= plus explicit auto_create flag on both adapters."""
        block = self._bootstrap_source()
        assert "PostgreSQLKnowledgeRevisionRepository(" in block
        assert "PostgreSQLProjectionStore(" in block
        assert block.count(
            "auto_create_table=settings.KNOWLEDGE_RUNTIME_AUTO_CREATE_TABLES"
        ) == 2

    def test_main_py_integrator_wired_to_app_state(self):
        block = self._bootstrap_source()
        assert "app.state.integrator = KnowledgeRuntimeIntegrator(" in block
        assert "revision_repository=revision_repository" in block
        assert "projection_store=projection_store" in block

    def test_main_py_failure_handling_preserved(self):
        """except → integrator=None (fail-soft) сохранён."""
        src = MAIN_PY.read_text(encoding="utf-8")
        assert "knowledge_runtime_bootstrap_failed" in src
        assert "app.state.integrator = None" in src
