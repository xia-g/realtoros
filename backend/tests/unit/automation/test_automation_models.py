"""Model-level persistence tests for the B5 automation schema (S1/P1).

Metadata-level (no DB): verifies the frozen DDL surface (freeze §4, plan §4.1)
as registered by the SQLAlchemy models —
- org isolation: I17/O1 (organization_id NOT NULL on tasks/reminders/escalations),
  O6 (nullable on job_executions/dead_letters, none on schedules)
- idempotency uniqueness: ID5 (job_key UNIQUE on aggregates), ID2
  (UNIQUE(job_key, attempt)), ID7 (UNIQUE(job_key) on dead_letters)
- VARCHAR + CHECK statuses (D5), UTC-only TIMESTAMPTZ (I18), SET NULL FKs
  (audit history is never cascade-deleted)
- zero dependencies on Organization Membership / Workflow persistence
  (B5.4 prohibitions — membership lives in ADR-054 / migrations 053+)

DB-level constraint enforcement (upgrade/downgrade, duplicate-key behaviour) is
covered by the migration verification battery (plan §16 P1, G1).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from sqlalchemy import DateTime, UniqueConstraint
from sqlalchemy.schema import Index as SAIndex

from backend.config import Settings
from backend.database import Base
import backend.models  # noqa: F401,F403 — register all models in Base.metadata

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

AUTOMATION_TABLES = (
    "automation_tasks",
    "automation_reminders",
    "automation_escalations",
    "automation_job_executions",
    "automation_dead_letters",
    "automation_schedules",
)

ORG_AGGREGATES = ("automation_tasks", "automation_reminders", "automation_escalations")

# Frozen status/task/priority CHECK literals (freeze §4, D5) — must match both
# the models and migrations 049–051 exactly.
CHECK_LITERALS = {
    "ck_automation_tasks_status": "status IN ('PENDING', 'IN_PROGRESS', 'COMPLETED', 'FAILED', 'EXPIRED', 'CANCELLED')",
    "ck_automation_tasks_task_type": "task_type IN ('REVIEW', 'ADVANCE_READY', 'ESCALATION', 'COMPLIANCE_REVIEW')",
    "ck_automation_tasks_priority": "priority IN ('LOW', 'NORMAL', 'MEDIUM', 'HIGH')",
    "ck_automation_reminders_status": "status IN ('PENDING', 'SENT', 'CANCELLED')",
    "ck_automation_reminders_reminder_type": "reminder_type IN ('SLA_WARNING', 'STAGE_ENTRY')",
    "ck_automation_escalations_status": "status IN ('TRIGGERED', 'RESOLVED', 'DISMISSED')",
    "ck_automation_escalations_level": "level >= 1",
    "ck_automation_job_executions_status": "status IN ('PENDING', 'CLAIMED', 'RUNNING', 'SUCCEEDED', 'RETRYABLE_FAILED', 'PERMANENTLY_FAILED', 'ABANDONED', 'DEAD_LETTERED')",
    "ck_automation_job_executions_attempt": "attempt >= 1",
    "ck_automation_dead_letters_status": "status IN ('PENDING_REVIEW', 'RESOLVED', 'IGNORED')",
    "ck_automation_dead_letters_max_attempts": "max_attempts >= 1",
    "ck_automation_schedules_schedule_type": "schedule_type IN ('CRON', 'INTERVAL', 'ONCE')",
}

MODELS_DIR = Path(__file__).resolve().parents[3] / "models"
MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "migrations" / "versions"


def _table(name: str):
    return Base.metadata.tables[f"automation.{name}"]


def _norm(value) -> str:
    return " ".join(str(value).split())


def _check_constraints(table) -> dict[str, str]:
    return {
        ck.name: _norm(ck.sqltext)
        for ck in table.constraints
        if ck.name is not None and ck.name.startswith("ck_")
    }


def _unique_constraint_cols(table) -> list[frozenset[str]]:
    return [
        frozenset(c.name for c in uc.columns)
        for uc in table.constraints
        if isinstance(uc, UniqueConstraint)
    ]


def _ast_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


# ---------------------------------------------------------------------------
# Schema registration (freeze §4 — 6 tables in schema `automation`)
# ---------------------------------------------------------------------------


def test_all_six_automation_tables_registered():
    for name in AUTOMATION_TABLES:
        table = Base.metadata.tables.get(f"automation.{name}")
        assert table is not None, f"missing automation.{name}"
        assert table.schema == "automation"


def test_models_exported_in_models_init():
    import backend.models as models_pkg

    expected = (
        "AutomationTask",
        "AutomationReminder",
        "AutomationEscalation",
        "AutomationJobExecution",
        "AutomationDeadLetter",
        "AutomationSchedule",
    )
    for name in expected:
        assert hasattr(models_pkg, name), f"backend.models.{name} missing"
        assert name in models_pkg.__all__, f"{name} not in backend.models.__all__"


# ---------------------------------------------------------------------------
# Org isolation (I17/O1/O6)
# ---------------------------------------------------------------------------


def test_organization_id_not_null_on_org_aggregates():
    for name in ORG_AGGREGATES:
        col = _table(name).c.organization_id
        assert col.nullable is False, f"{name}.organization_id must be NOT NULL (I17/O1)"


def test_organization_id_nullable_on_executions_and_dead_letters():
    for name in ("automation_job_executions", "automation_dead_letters"):
        col = _table(name).c.organization_id
        assert col.nullable is True, f"{name}.organization_id must be NULL (O6)"


def test_schedules_have_no_organization_id():
    assert "organization_id" not in _table("automation_schedules").c, "schedules are system-wide (O6)"


def test_all_org_aggregates_have_org_scope_index():
    for name in ORG_AGGREGATES:
        index_names = {idx.name for idx in _table(name).indexes}
        assert f"ix_{name}_organization_id_status" in index_names


# ---------------------------------------------------------------------------
# Idempotency uniqueness (ID2/ID5/ID7)
# ---------------------------------------------------------------------------


def test_job_key_unique_on_aggregates():
    for name in ORG_AGGREGATES:
        assert frozenset({"job_key"}) in _unique_constraint_cols(_table(name)), f"{name} lacks UNIQUE(job_key) (ID5)"


def test_executions_unique_job_key_attempt():
    assert frozenset({"job_key", "attempt"}) in _unique_constraint_cols(
        _table("automation_job_executions")
    ), "UNIQUE(job_key, attempt) missing (ID2)"


def test_executions_claim_token_unique_and_work_id_column():
    """S6 part 1 (migration 055): claim_token is UNIQUE (uuid4 per claim, NULLs
    never conflict) and work_id materializes the ExecutionWork descriptor."""
    table = _table("automation_job_executions")
    assert frozenset({"claim_token"}) in _unique_constraint_cols(table), (
        "UNIQUE(claim_token) missing (S6 claiming protocol)"
    )
    assert "work_id" in table.c, "work_id column missing (ExecutionWork.work_id)"
    assert table.c.work_id.nullable is True, "work_id must be nullable (system-wide work may omit it)"
    assert table.c.claim_token.nullable is True, "claim_token nullable until claimed"


def test_dead_letters_unique_job_key():
    assert frozenset({"job_key"}) in _unique_constraint_cols(
        _table("automation_dead_letters")
    ), "UNIQUE(job_key) missing (ID7)"


def test_schedules_schedule_key_unique():
    assert frozenset({"schedule_key"}) in _unique_constraint_cols(_table("automation_schedules"))


# ---------------------------------------------------------------------------
# VARCHAR + CHECK (D5) — model CHECKs match the frozen literals
# ---------------------------------------------------------------------------


def test_check_constraints_match_frozen_literals():
    for name in AUTOMATION_TABLES:
        checks = _check_constraints(_table(name))
        for ck_name, literal in CHECK_LITERALS.items():
            if ck_name.startswith(f"ck_{name}"):
                assert checks.get(ck_name) == _norm(literal), f"{ck_name} mismatch in {name}"


def test_check_literals_present_in_migrations():
    """Models and migrations 049–051 (+ 055 for the S6 execution lifecycle)
    must agree on every CHECK literal (D5)."""
    sources = "".join(
        (MIGRATIONS_DIR / f).read_text(encoding="utf-8")
        for f in (
            "049_automation_schema_core_tables.py",
            "050_automation_execution_schedules.py",
            "051_automation_dead_letters.py",
            "055_execution_lifecycle_states.py",  # S6: execution status CHECK widened (055)
        )
    )
    for literal in CHECK_LITERALS.values():
        assert _norm(literal) in _norm(sources), f"CHECK literal missing from migrations: {literal}"


# ---------------------------------------------------------------------------
# UTC-only (I18) — every DateTime column is TIMESTAMPTZ
# ---------------------------------------------------------------------------


def test_all_datetime_columns_are_tz_aware():
    for name in AUTOMATION_TABLES:
        table = _table(name)
        for col in table.columns:
            if isinstance(col.type, DateTime):
                assert col.type.timezone is True, f"{name}.{col.name} must be TIMESTAMPTZ (I18)"


def test_notifications_organization_id_is_tz_aware_style_consistent():
    """052 touches notifications — the additive org column exists in the model."""
    notifications = Base.metadata.tables["notifications"]
    assert "organization_id" in notifications.c


# ---------------------------------------------------------------------------
# FKs — SET NULL only (audit history is never cascade-deleted)
# ---------------------------------------------------------------------------


def test_automation_fks_never_cascade():
    for name in AUTOMATION_TABLES:
        table = _table(name)
        for fk in table.foreign_keys:
            assert fk.ondelete == "SET NULL", f"{name} FK {fk.name} uses {fk.ondelete!r} — SET NULL required"


def test_notifications_org_fk_is_set_null():
    notifications = Base.metadata.tables["notifications"]
    fk = notifications.c.organization_id.foreign_keys
    assert len(fk) == 1
    fk = next(iter(fk))
    assert fk.ondelete == "SET NULL"
    assert fk.column.table.schema == "compliance"
    assert fk.column.table.name == "organization_profiles"


# ---------------------------------------------------------------------------
# Index surface (freeze §4, plan §6)
# ---------------------------------------------------------------------------


def test_partial_indexes_present():
    expected = {
        "automation_tasks": {
            "ix_automation_tasks_due_date_pending": "status = 'PENDING'",
            "ix_automation_tasks_status_pending": "status = 'PENDING'",
        },
        "automation_reminders": {
            "ix_automation_reminders_send_at_pending": "status = 'PENDING' AND sent_at IS NULL",
        },
        "automation_job_executions": {
            "ix_automation_job_executions_claimable_due": "status IN ('PENDING', 'RETRYABLE_FAILED')",
            "ix_automation_job_executions_claim_expires_at": "status IN ('CLAIMED', 'RUNNING')",
        },
        "automation_dead_letters": {
            "ix_automation_dead_letters_status_pending_review": "status = 'PENDING_REVIEW'",
        },
        "automation_schedules": {
            "ix_automation_schedules_next_run_at_active": "is_active",
        },
    }
    for table_name, idx_map in expected.items():
        table = _table(table_name)
        for idx_name, where in idx_map.items():
            index = next(i for i in table.indexes if i.name == idx_name)
            pg_where = index.dialect_options["postgresql"]["where"]
            assert _norm(pg_where) == _norm(where), f"{idx_name} predicate mismatch"


def test_execution_history_index_present():
    table = _table("automation_job_executions")
    index = next(i for i in table.indexes if i.name == "ix_automation_job_executions_job_key_attempt")
    # attempt is DESC — a desc() expression, so it appears in .expressions, not .columns
    assert str(index.expressions[0]) == "automation_job_executions.job_key"
    assert "attempt DESC" in str(index.expressions[1])


def test_org_scoped_inspection_indexes_present():
    for table_name in ("automation_job_executions", "automation_dead_letters"):
        assert f"ix_{table_name}_organization_id" in {i.name for i in _table(table_name).indexes}


# ---------------------------------------------------------------------------
# B5.4 prohibitions — no Membership / Workflow persistence dependencies
# ---------------------------------------------------------------------------


def test_automation_models_have_no_membership_dependency():
    """Membership lives in ADR-054 / migrations 053+ — automation models must
    not reference organization_members or any membership source."""
    for path in MODELS_DIR.glob("automation_*.py"):
        imports = _ast_imports(path)
        forbidden = {"organization_members", "membership"}
        assert not (imports & forbidden), f"{path.name} imports membership symbols: {imports & forbidden}"


def test_automation_models_have_no_workflow_persistence_imports():
    """I24: Automation does not read/write workflow/deal/compliance persistence.
    Model FKs reference deals/users/deal_slas by string only — no ORM imports."""
    forbidden_prefixes = ("backend.models.deal_workflow", "backend.models.deal_checkpoint",
                          "backend.models.deal_playbook", "backend.models.deal_sla",
                          "backend.services", "backend.compliance")
    for path in MODELS_DIR.glob("automation_*.py"):
        imports = _ast_imports(path)
        hits = {i for i in imports if any(i.startswith(p) for p in forbidden_prefixes)}
        assert not hits, f"{path.name} imports forbidden persistence modules: {hits}"


def test_automation_models_only_import_base_from_backend():
    allowed_backend = {"backend.models.base"}
    for path in MODELS_DIR.glob("automation_*.py"):
        imports = _ast_imports(path)
        backend_imports = {i for i in imports if i.startswith("backend")}
        assert backend_imports <= allowed_backend, f"{path.name} imports {backend_imports - allowed_backend}"


# ---------------------------------------------------------------------------
# Feature flags (plan §15) — safe defaults
# ---------------------------------------------------------------------------


def test_automation_feature_flags_default_off():
    # _env_file=None isolates the class defaults; required secrets passed explicitly.
    s = Settings(_env_file=None, SECRET_KEY="test", AI_CHATGPT_API_KEY="test")
    assert s.AUTOMATION_PERSISTENCE_ENABLED is False
    assert s.AUTOMATION_SCHEDULER_ENABLED is False
    assert s.AUTOMATION_SLA_SCANNING_ENABLED is False
    assert s.AUTOMATION_NOTIFICATION_DISPATCH_ENABLED is False
    assert s.AUTOMATION_DLQ_REPLAY_ENABLED is False


def test_automation_assignment_strategy_default_deal_scoped():
    s = Settings(_env_file=None, SECRET_KEY="test", AI_CHATGPT_API_KEY="test")
    assert s.AUTOMATION_ASSIGNMENT_STRATEGY == "deal_scoped"


def test_automation_flags_env_scoped():
    """Flags are env-scoped: setting the env var must flip the default."""
    import os

    os.environ["AUTOMATION_PERSISTENCE_ENABLED"] = "1"
    os.environ["AUTOMATION_ASSIGNMENT_STRATEGY"] = "membership"
    try:
        s = Settings(_env_file=None, SECRET_KEY="test", AI_CHATGPT_API_KEY="test")
        assert s.AUTOMATION_PERSISTENCE_ENABLED is True
        assert s.AUTOMATION_ASSIGNMENT_STRATEGY == "membership"
    finally:
        os.environ.pop("AUTOMATION_PERSISTENCE_ENABLED", None)
        os.environ.pop("AUTOMATION_ASSIGNMENT_STRATEGY", None)
