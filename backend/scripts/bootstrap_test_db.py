"""Bring an empty PostgreSQL database to the test state in one command.

Replaces the hand-run sequence in ``docs/architecture/target-database/
RUNBOOK_FRESH_DB.md``: canonical bootstrap, DDL 090–121 in the order the
release chain expects, runtime privileges (twice), demo fixtures.

Usage::

    python -m backend.scripts.bootstrap_test_db \
        --admin-dsn "postgresql://postgres@127.0.0.1:5432/reos_dev" \
        --runtime-role reos_rls [--create-db] [--seed] [--stamp-alembic]

It creates the runtime role when missing (``LOGIN NOBYPASSRLS``, no password —
set one separately), runs ``execute_partitioning.py`` after the last migration
and finishes with ``init_runtime_privileges --verify-only``.

The script needs the ``psql`` binary (it passes ``-v runtime_role=...`` to the
migrations) and runs every file with ``--single-transaction`` and
``ON_ERROR_STOP=1``. Re-running it on a database that is already built is safe
for the idempotent files; the ones that are not (090, 098) stop with their own
error instead of silently changing data.

``098B_p0b_ledger_structural_integrity.sql`` is mandatory: 099 refuses to run
without its objects. It is applied through ``backend/scripts/p0b_apply_098b.py``
(the wrapper seals the FK baseline artifact, then calls 098B with
``artifact_verified=1``), so the chain here is 098 → 098B → 099.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DDL = ROOT / "backend" / "migrations" / "ddl"

#: Applied before the runtime privilege matrix (101 widens, init narrows).
BEFORE_PRIVILEGES = [
    "090_outbox_definer_role.sql",
    "091_outbox_definer_failure_path.sql",
    "092_partition_maintenance_log_v2.sql",
    "093_settings_registry.sql",
    "094_outbox_claim_batch_skip_inactive_tenants.sql",
    "095_outbox_archive_schema.sql",
    "096_knowledge_revisions.sql",
    "096_knowledge_revisions_runtime_grants.sql",
    "097_knowledge_revisions_tenant_fk.sql",
    "098_p0b_ledger_integrity_and_preauth_ddl.sql",
    "099_p0b_definer_ownership.sql",
    "100_p0b_identity_rls.sql",
    "101_p0b_runtime_acl.sql",
]

#: Applied after the first privilege pass; new objects need a second one.
AFTER_PRIVILEGES = [
    "107_p0b_audit_runtime_privileges.sql",
    "108_posting_idempotency.sql",
    "109_soft_delete_read_policy.sql",
    "110_document_intake_chain.sql",
    "111_ai_task_settings.sql",
    "112_post_ocr_apply_settings.sql",
    "113_document_intake_canonical_link.sql",
    "114_draft_deals.sql",
    "115_bank_statement_settings.sql",
    "116_audit_access_log.sql",
    "117_api_keys.sql",
    "118_session_ttl.sql",
    "119_post_ocr_auto_apply_flags.sql",
    "120_documents_soft_delete_policy.sql",
    "121_document_calendar_settings.sql",
    "122_deal_tax_settings.sql",
    "123_property_attributes.sql",
    "124_payment_domain.sql",
    "125_payment_order_source.sql",
    "126_llm_runtime_settings.sql",
    "127_operation_review.sql",
]

ALEMBIC_REVISION = "001_canonical_schema_baseline"


def _psql(dsn: str, sql_file: Path, runtime_role: str, extra_vars: dict[str, str] | None = None) -> None:
    cmd = [
        "psql",
        "--single-transaction",
        "-v",
        "ON_ERROR_STOP=1",
        "-v",
        f"runtime_role={runtime_role}",
    ]
    for key, value in (extra_vars or {}).items():
        cmd += ["-v", f"{key}={value}"]
    cmd += ["-q", "-d", dsn, "-f", str(sql_file)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        sys.stderr.write(f"FAILED {sql_file.name}\n{result.stdout}{result.stderr}")
        raise SystemExit(1)
    print(f"ok  {sql_file.name}")


def _run_privileges(dsn: str, runtime_role: str, *extra: str) -> None:
    cmd = [
        sys.executable,
        "-m",
        "backend.scripts.init_runtime_privileges",
        "--admin-dsn",
        dsn,
        "--runtime-role",
        runtime_role,
        *extra,
    ]
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(1)
    print("ok  init_runtime_privileges", " ".join(extra) or "(apply)")


def _ensure_role(dsn: str, runtime_role: str) -> None:
    import psycopg
    from psycopg import sql

    with psycopg.connect(dsn, autocommit=True) as conn:
        if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (runtime_role,)).fetchone():
            print(f"skip runtime role {runtime_role} (exists)")
            return
        conn.execute(
            sql.SQL("CREATE ROLE {} LOGIN NOBYPASSRLS").format(sql.Identifier(runtime_role))
        )
    print(f"ok  runtime role {runtime_role} created (set its password separately)")


def _partition(dsn: str) -> None:
    env = dict(os.environ)
    env["DATABASE_SYNC_URL"] = dsn
    result = subprocess.run(
        [sys.executable, "backend/scripts/execute_partitioning.py"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(1)
    print("ok  execute_partitioning.py")


def _apply_098b(dsn: str, runtime_role: str) -> None:
    import psycopg

    with psycopg.connect(dsn) as conn:
        applied = conn.execute(
            """
            SELECT
              EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                       WHERE n.nspname = 'app' AND p.proname = 'fn_verify_ledger_complete'),
              EXISTS (SELECT 1 FROM pg_constraint
                       WHERE conrelid = 'app.posting_legs'::regclass
                         AND conname = 'fk_posting_legs_entry_tenant')
            """
        ).fetchone()
    if all(applied):
        print("skip 098B (already applied)")
        return
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "backend.scripts.p0b_apply_098b",
            "--db",
            dsn,
            "--runtime-role",
            runtime_role,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(1)
    print("ok  098B_p0b_ledger_structural_integrity.sql")


def _create_database(admin_dsn: str) -> None:
    import psycopg

    try:
        conn = psycopg.connect(admin_dsn, autocommit=True)
    except psycopg.OperationalError:
        # The target database does not exist yet: create it from the maintenance one.
        from urllib.parse import urlparse

        parsed = urlparse(admin_dsn)
        name = parsed.path.lstrip("/")
        if not name:
            raise SystemExit("--create-db needs a DSN that names the target database")
        maintenance = parsed._replace(path="/postgres").geturl()
        with psycopg.connect(maintenance, autocommit=True) as conn:
            conn.execute(f'CREATE DATABASE "{name}"')
        print(f"db  {name} created")
        return

    with conn:
        name = conn.execute("SELECT current_database()").fetchone()[0]
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (name,)
        ).fetchone()
        print(f"db  {name} {'already exists' if exists else 'present'}")


def _stamp_alembic(dsn: str) -> None:
    from urllib.parse import urlparse

    parsed = urlparse(dsn)
    env = dict(os.environ)
    env.update(
        {
            "ALEMBIC_DATABASE_URL": dsn,
            "ALEMBIC_ALLOW_TCP": "1",
            "ALEMBIC_ALLOW_DB": parsed.path.lstrip("/"),
            "ALEMBIC_ALLOW_HOST": parsed.hostname or "127.0.0.1",
            "ALEMBIC_ALLOW_PORT": str(parsed.port or 5432),
        }
    )
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "stamp", ALEMBIC_REVISION],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        combined = result.stdout + result.stderr
        if "!= allowed database" in combined:
            # backend/migrations/env.py pins the canonical .env database name for loopback TCP.
            print(
                "warn alembic stamp skipped: the migration guard allows only the canonical "
                f".env database name, not {parsed.path.lstrip('/')!r}"
            )
            return
        sys.stderr.write(combined)
        raise SystemExit(1)
    print(f"ok  alembic stamp {ALEMBIC_REVISION}")


def _seed(dsn: str) -> None:
    env = dict(os.environ)
    sep = "&" if "?" in dsn else "?"
    env["DATABASE_SYNC_URL"] = dsn + sep + "options=-csearch_path%3Dapp%2Cpublic"
    for script in ("backend/scripts/seed_dev.py", "backend/scripts/seed_production_demo.py"):
        result = subprocess.run(
            [sys.executable, script],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            sys.stderr.write(f"{script}\n" + result.stdout + result.stderr)
            raise SystemExit(1)
        tail = result.stdout.strip().splitlines()
        print(tail[-1] if tail else f"ok  {script}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--admin-dsn", required=True, help="superuser DSN of the target database")
    parser.add_argument("--runtime-role", required=True, help="NOBYPASSRLS runtime role, e.g. reos_rls")
    parser.add_argument("--create-db", action="store_true", help="create the database when missing")
    parser.add_argument("--seed", action="store_true", help="run seed_dev.py (demo agency + demo documents/deals, both idempotent)")
    parser.add_argument("--stamp-alembic", action="store_true", help="alembic stamp the canonical baseline")
    parser.add_argument("--verify-only", action="store_true", help="only run the privilege verification")
    args = parser.parse_args()

    if shutil.which("psql") is None:
        raise SystemExit("psql is required (PostgreSQL client)")

    if args.verify_only:
        _run_privileges(args.admin_dsn, args.runtime_role, "--verify-only")
        return

    if args.create_db:
        _create_database(args.admin_dsn)

    _ensure_role(args.admin_dsn, args.runtime_role)
    _psql(args.admin_dsn, DDL / "canonical_schema_bootstrap.sql", args.runtime_role)
    for name in BEFORE_PRIVILEGES:
        if name.startswith("099"):
            _apply_098b(args.admin_dsn, args.runtime_role)
        _psql(args.admin_dsn, DDL / name, args.runtime_role)

    _run_privileges(args.admin_dsn, args.runtime_role)
    for name in AFTER_PRIVILEGES:
        _psql(args.admin_dsn, DDL / name, args.runtime_role)
    _run_privileges(args.admin_dsn, args.runtime_role)
    _partition(args.admin_dsn)

    if args.stamp_alembic:
        _stamp_alembic(args.admin_dsn)
    if args.seed:
        _seed(args.admin_dsn)

    _run_privileges(args.admin_dsn, args.runtime_role, "--verify-only")
    print("RESULT: OK — database is at the test state")


if __name__ == "__main__":
    main()
