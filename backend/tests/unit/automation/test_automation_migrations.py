"""Migration-structure tests for B5 P1 (049–052).

Verifies the revision chain (048 → 049 → 050 → 051 → 052, single head),
deterministic naming, upgrade/downgrade presence, and that B5 migrations create
exactly the frozen surface (freeze §4, plan §6) — and nothing of org-membership
(053+ is reserved for ADR-054, `public.organization_members`).

DB-level upgrade/downgrade battery (empty → head, 048 → head, downgrade 052 →
048, constraint enforcement) runs against a throwaway PostgreSQL database in
the P1 verification script (plan §16 P1 / G1) — not in this file.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / "migrations" / "versions"

# (filename, revision, down_revision)
B5_MIGRATIONS = (
    ("049_automation_schema_core_tables.py", "049_automation_schema_core_tables", "048_create_document_intake_table"),
    ("050_automation_execution_schedules.py", "050_automation_execution_schedules", "049_automation_schema_core_tables"),
    ("051_automation_dead_letters.py", "051_automation_dead_letters", "050_automation_execution_schedules"),
    ("052_notifications_organization_id.py", "052_notifications_organization_id", "051_automation_dead_letters"),
)


def _load(filename: str):
    path = MIGRATIONS_DIR / filename
    assert path.exists(), f"missing migration file {filename}"
    spec = importlib.util.spec_from_file_location(f"b5_migration_{filename[:-3]}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _source(filename: str) -> str:
    return (MIGRATIONS_DIR / filename).read_text(encoding="utf-8")


def test_linear_chain_048_to_052_single_head():
    for filename, revision, down_revision in B5_MIGRATIONS:
        module = _load(filename)
        assert module.revision == revision, f"{filename}: revision mismatch"
        assert module.down_revision == down_revision, f"{filename}: down_revision mismatch"


def test_no_other_migration_references_b5_revisions():
    """Nothing OUTSIDE 049–052 may branch from or continue the B5 chain.

    Documented exception (freeze §12 / proposal §13, resolved at merge
    2026-08-05): B5 landed first (049–052 merged into feature/org-membership),
    so the OM membership migration continues the chain linearly at
    ``054_organization_members`` (renumbered from 053) with
    down_revision = 052 — symbolic order, membership before B5 G6.
    """
    b5_revisions = {rev for _, rev, _ in B5_MIGRATIONS}
    b5_filenames = {f for f, _, _ in B5_MIGRATIONS}
    # The single sanctioned continuation of the B5 chain (freeze §12/proposal §13).
    om_continuation = {"054_organization_members.py"}
    for path in MIGRATIONS_DIR.glob("*.py"):
        if (
            path.name.startswith("__")
            or path.name in b5_filenames
            or path.name in om_continuation
        ):
            continue
        module = _load(path.name)
        downs = module.down_revision
        if isinstance(downs, str):
            downs = [downs]
        for down in downs or []:
            assert down not in b5_revisions, f"{path.name} references B5 revision {down}"


def test_revision_ids_match_filenames():
    for filename, revision, _ in B5_MIGRATIONS:
        assert filename.startswith(revision), f"{filename} does not start with revision id {revision}"


def test_upgrade_and_downgrade_present():
    for filename, _, _ in B5_MIGRATIONS:
        module = _load(filename)
        assert callable(getattr(module, "upgrade", None)), f"{filename}: no upgrade()"
        assert callable(getattr(module, "downgrade", None)), f"{filename}: no downgrade()"


def test_049_creates_schema_and_three_core_tables():
    src = _source("049_automation_schema_core_tables.py")
    assert "CREATE SCHEMA IF NOT EXISTS automation" in src
    for table in ("automation_tasks", "automation_reminders", "automation_escalations"):
        assert f'"{table}"' in src, f"{table} missing from 049"
    # org snapshot NOT NULL (I17) — one per org aggregate
    assert src.count('"organization_id", sa.Uuid(), nullable=False') == 3, "I17: 3 org aggregates must have organization_id NOT NULL"


def test_050_creates_executions_and_schedules():
    src = _source("050_automation_execution_schedules.py")
    assert '"automation_job_executions"' in src
    assert '"automation_schedules"' in src
    assert "uq_automation_job_executions_job_key_attempt" in src, "UNIQUE(job_key, attempt) missing (ID2)"
    assert "uq_automation_schedules_schedule_key" in src
    # O6: executions organization_id nullable
    assert '"organization_id", sa.Uuid(), nullable=True' in src
    # claim lease fields (plan §7.2)
    assert '"claimed_by"' in src and '"claim_expires_at"' in src and '"next_attempt_at"' in src


def test_051_creates_dead_letters():
    src = _source("051_automation_dead_letters.py")
    assert '"automation_dead_letters"' in src
    assert "uq_automation_dead_letters_job_key" in src, "UNIQUE(job_key) missing (ID7)"
    assert '"organization_id", sa.Uuid(), nullable=True' in src, "O6: DLQ org nullable"
    assert "fk_automation_dead_letters_resolved_by" in src


def test_052_adds_notifications_organization_id():
    src = _source("052_notifications_organization_id.py")
    assert '"organization_id", sa.Uuid(), nullable=True' in src, "052 must add nullable organization_id"
    assert "ix_notifications_organization_id" in src
    assert "fk_notifications_organization_id" in src
    assert "referent_schema=\"compliance\"" in src or "referent_schema='compliance'" in src


def test_052_is_guarded_and_idempotent():
    """Additive ALTER on an existing table must carry inspector guards
    (remediation pattern 044/048 — re-runnable on partially-applied DBs)."""
    src = _source("052_notifications_organization_id.py")
    assert "sa.inspect(bind).get_columns" in src
    assert "sa.inspect(bind).get_indexes" in src
    assert "sa.inspect(bind).get_foreign_keys" in src


# ---------------------------------------------------------------------------
# 055 — S6 execution lifecycle states + durable claiming columns
# (linear continuation of the chain: 054 → 055; single head).
# ---------------------------------------------------------------------------


def test_055_continues_chain_from_054():
    module = _load("055_execution_lifecycle_states.py")
    assert module.revision == "055_execution_lifecycle_states"
    assert module.down_revision == "054_organization_members"
    assert callable(module.upgrade) and callable(module.downgrade)


def test_055_widens_status_check_and_adds_claiming_columns():
    """Schema insufficiency proof (S6 part 1): the 3-state CHECK cannot store
    PENDING/CLAIMED/RUNNING/etc. — 055 widens it and adds claim_token/work_id."""
    src = _source("055_execution_lifecycle_states.py")
    assert "ck_automation_job_executions_status" in src
    for state in ("PENDING", "CLAIMED", "RUNNING", "SUCCEEDED",
                  "RETRYABLE_FAILED", "PERMANENTLY_FAILED", "ABANDONED", "DEAD_LETTERED"):
        assert state in src, f"055 must allow status {state}"
    assert '"claim_token", sa.String(36)' in src
    assert '"work_id", sa.String(128)' in src
    assert "uq_automation_job_executions_claim_token" in src


def test_055_repoints_partial_indexes():
    """Old partial-index predicates reference states that no longer exist;
    055 replaces them with the claimable-due and expired-claim indexes."""
    src = _source("055_execution_lifecycle_states.py")
    assert "ix_automation_job_executions_claimable_due" in src
    assert "ix_automation_job_executions_claim_expires_at" in src
    assert "ix_automation_job_executions_status_failed" in src  # dropped
    assert "ix_automation_job_executions_next_attempt_at_retrying" in src  # dropped


def test_055_downgrade_restores_previous_surface():
    src = _source("055_execution_lifecycle_states.py")
    downgrade = src.split("def downgrade()")[1]
    assert "status IN ('RETRYING', 'SUCCESS', 'FAILED')" in downgrade
    assert "'RETRYING'" in downgrade
    assert "drop_column" in downgrade
    assert "ix_automation_job_executions_status_failed" in downgrade


def test_no_organization_membership_in_b5_migrations():
    """053+ is reserved for org-membership (ADR-054); 049–052 must not contain it."""
    for filename, _, _ in B5_MIGRATIONS:
        assert "organization_members" not in _source(filename), f"{filename} must not create membership tables"


def test_deterministic_constraint_naming():
    """All B5 constraint/index names are explicit and deterministic (no auto-hash names)."""
    src = "".join(_source(f) for f, _, _ in B5_MIGRATIONS)
    assert "uq_automation" in src and "ck_automation" in src and "ix_automation" in src
    assert "ix_notifications_organization_id" in src


def test_b5_migrations_do_not_touch_workflow_tables():
    for filename, _, _ in B5_MIGRATIONS:
        src = _source(filename)
        for forbidden in ("deal_workflow", "deal_checkpoints", "playbook", "compliance.organization_profiles",
                          "organization_members"):
            if forbidden == "compliance.organization_profiles":
                # 052 references compliance.organization_profiles as FK target (plan §6) — allowed.
                if filename.startswith("052"):
                    continue
            assert forbidden not in src, f"{filename} must not touch {forbidden} (I24/I30/B5.4)"


# ---------------------------------------------------------------------------
# 056 — S7 notification-request fields (N1–N4)
# (linear continuation of the chain: 055 → 056; single head).
# ---------------------------------------------------------------------------

S7_COLUMNS = (
    "dedup_key",
    "source_aggregate_type",
    "source_aggregate_id",
    "deal_id",
    "task_id",
    "workflow_id",
    "template_key",
    "causation_id",
    "correlation_id",
    "requested_at",
)


def test_056_continues_chain_from_055():
    module = _load("056_notification_request_fields.py")
    assert module.revision == "056_notification_request_fields"
    assert module.down_revision == "055_execution_lifecycle_states"
    assert callable(module.upgrade) and callable(module.downgrade)


def test_056_adds_all_ten_request_columns_nullable():
    """D2: the 10 additive NULLABLE notification-request columns (plan §14
    N1–N4); source refs carry NO FKs; workflow_id reserved (W1)."""
    src = _source("056_notification_request_fields.py")
    for col in S7_COLUMNS:
        assert f'"{col}"' in src, f"056 must add {col}"
    assert 'sa.String(255)' in src  # dedup_key / causation_id / correlation_id
    assert 'sa.String(50)' in src   # source_aggregate_type
    assert 'sa.String(100)' in src  # template_key
    assert 'sa.Uuid()' in src       # source refs + source_aggregate_id
    assert 'sa.DateTime(timezone=True)' in src  # requested_at (I18, UTC)
    # All additive columns are NULLABLE (the add_column loop passes
    # nullable=True for every column) — legacy writers (3 consumers +
    # NotificationService) only write pre-056 columns → unaffected.
    assert "sa.Column(name, col_type, nullable=True)" in src
    assert "nullable=False" in src  # downgrade reverts user_id NOT NULL


def test_056_partial_unique_dedup_backstop():
    """N4: partial UNIQUE ON notifications(dedup_key) WHERE dedup_key IS NOT
    NULL — the final dedup backstop; legacy NULL rows are untouched."""
    src = _source("056_notification_request_fields.py")
    assert "uq_notifications_dedup_key" in src
    assert "dedup_key IS NOT NULL" in src
    assert "unique=True" in src
    assert '["dedup_key"]' in src


def test_056_composite_organization_status_index():
    """Org-scoped delivery scan (org → status order)."""
    src = _source("056_notification_request_fields.py")
    assert "ix_notifications_organization_status" in src
    assert '["organization_id", "status"]' in src


def test_056_user_id_becomes_nullable():
    """N3: escalation without a resolved recipient persists with user_id NULL;
    legacy writers always pass a user_id → unaffected."""
    src = _source("056_notification_request_fields.py")
    assert 'existing_type=sa.Uuid()' in src
    assert "nullable=True" in src
    assert '"user_id"' in src


def test_056_downgrade_reverts_user_id_guarded():
    """Downgrade 056 → 055 reverts user_id NOT NULL GUARDED: refuses when NULL
    rows exist (documented data-loss caveat, S7 §4.2)."""
    src = _source("056_notification_request_fields.py")
    downgrade = src.split("def downgrade()")[1]
    assert "user_id IS NULL" in downgrade
    assert "RuntimeError" in downgrade
    assert "drop_column" in downgrade
    # Index drops reference the named constants (declared at module level).
    assert "PARTIAL_UNIQUE_INDEX" in downgrade
    assert "COMPOSITE_INDEX" in downgrade


def test_056_is_guarded_and_idempotent():
    """Additive ALTER on an existing table must carry inspector guards
    (remediation pattern 044/048/052 — re-runnable on partially-applied DBs)."""
    src = _source("056_notification_request_fields.py")
    assert "sa.inspect(bind).get_columns" in src
    assert "sa.inspect(bind).get_indexes" in src


def test_056_does_not_touch_workflow_tables():
    src = _source("056_notification_request_fields.py")
    for forbidden in ("deal_workflow", "deal_checkpoints", "playbook", "organization_members"):
        assert forbidden not in src, f"056 must not touch {forbidden} (I24/I30/B5.4)"
