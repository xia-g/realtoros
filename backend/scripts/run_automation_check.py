#!/usr/bin/env python3
"""Manual verification of everything the automation would run (Owner decision 11).

The scheduler and every automation flag stay OFF; this script runs the same
steps by hand on dev/staging so the operator can see each one succeed:

  0. privileges — the runtime role holds the grants the API needs (WI-2;
                  missing entries are named, the check is read-only)
  1. settings   — the effective retention/limit values from ``public.system_settings``
  2. schema     — the canonical tables the steps rely on exist
  3. partitions — ``outbox.fn_ensure_partitions`` (dry-run rolls the transaction back)
  4. dedup      — rows in ``app.consumer_dedup_log`` older than the retention window
  5. retire     — outbox partitions past ``retention.outbox_partition_months``
                  (deletion is reported as BLOCKED: DEF-P06F-OUTBOX-MAINT-001)
  6. reconciler — orphan sweep readiness (needs object-storage config, else skipped)

Usage:
    python -m backend.scripts.run_automation_check                # dry-run report
    python -m backend.scripts.run_automation_check --apply        # perform changes
    python -m backend.scripts.run_automation_check --json         # machine-readable

Exit code 0 when no step failed, 1 otherwise. ``--apply`` is refused on a DSN
that looks like production unless ``--allow-production-dsn`` is also given.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import create_engine, text

from backend.config import settings
from backend.core.settings import load_effective_settings_sync

PRODUCTION_MARKERS = ("prod", "production", "live")


def _dsn(args: argparse.Namespace) -> str:
    dsn = args.dsn or settings.DATABASE_SYNC_URL
    if not dsn:
        raise SystemExit("DATABASE_SYNC_URL is not configured; pass --dsn")
    return dsn


def _looks_production(dsn: str) -> bool:
    lowered = dsn.lower()
    return any(marker in lowered for marker in PRODUCTION_MARKERS)


def _check_settings(effective: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "retention.outbox_partition_months",
        "retention.outbox_dedup_days",
        "retention.orphan_storage_days",
        "retention.orphan_grace_hours",
        "limits.page_size_default",
    )
    return {
        "step": "settings",
        "status": "ok",
        "detail": {key: effective[key] for key in keys},
    }


def _check_sla_scan_schedule(conn) -> dict[str, Any]:
    """Canonical SLA scan row vs the desired state (read-only, no writes).

    ``automation.automation_schedules`` is a system table: the runtime only
    reads it, so a missing or mismatched row is fixed by the admin-executor
    (``python -m backend.scripts.apply_sla_scan_schedule --apply``), not here.
    """
    from backend.infrastructure.automation.runtime_composition import (
        ProductionAutomationConfig,
    )
    from backend.services.automation.system_schedules import (
        SLA_SCAN_SCHEDULE_KEY,
        SlaScanRuntimeFlags,
        evaluate_sla_scan_dependencies,
    )

    config = ProductionAutomationConfig.from_settings(settings)
    flags = SlaScanRuntimeFlags(
        scheduler_enabled=config.scheduler_enabled,
        leader_election_enabled=config.leader_election_enabled,
        reconciliation_enabled=config.reconciliation_enabled,
        claiming_enabled=config.claiming_enabled,
        execution_enabled=config.execution_enabled,
        recovery_enabled=config.recovery_enabled,
        sla_scan_enabled=config.sla_scan_enabled,
        sla_breach_consumer_enabled=config.sla_breach_consumer_enabled,
    )
    matrix = evaluate_sla_scan_dependencies(flags)
    desired_active = flags.sla_scan_enabled and matrix.ok
    try:
        row = conn.execute(
            text(
                "SELECT is_active FROM automation.automation_schedules "
                "WHERE schedule_key = :key"
            ),
            {"key": SLA_SCAN_SCHEDULE_KEY},
        ).first()
    except Exception as exc:  # schema/table absent or not readable
        return {
            "step": "sla_scan_schedule",
            "status": "error",
            "detail": {"error": str(exc), "schedule_key": SLA_SCAN_SCHEDULE_KEY},
        }
    exists = row is not None
    is_active = bool(exists and row[0])
    ok = exists and is_active == desired_active
    return {
        "step": "sla_scan_schedule",
        "status": "ok" if ok else "error",
        "detail": {
            "schedule_key": SLA_SCAN_SCHEDULE_KEY,
            "exists": exists,
            "is_active": is_active,
            "desired_active": desired_active,
            "blocked": flags.sla_scan_enabled and not matrix.ok,
            "missing_dependencies": list(matrix.missing),
            **(
                {}
                if ok
                else {
                    "hint": "python -m backend.scripts.apply_sla_scan_schedule "
                    "--dsn <admin dsn> --apply"
                }
            ),
        },
    }


def _check_privileges(conn) -> dict[str, Any]:
    """The runtime role's grants, as a named failure list (read-only)."""
    from backend.scripts.init_runtime_privileges import forbidden_checks, required_checks

    role = conn.execute(text("SELECT current_user")).scalar()
    missing: list[str] = []
    for kind, object_name, privilege in required_checks():
        statement = (
            "SELECT has_schema_privilege(current_user, :object, :privilege)"
            if kind == "schema"
            else "SELECT has_table_privilege(current_user, CAST(:object AS regclass), :privilege)"
        )
        try:
            held = conn.execute(
                text(statement), {"object": object_name, "privilege": privilege}
            ).scalar()
        except Exception:  # unknown object — a missing object is also a missing privilege
            missing.append(f"{object_name}:{privilege} (object not found)")
            continue
        if not held:
            missing.append(f"{object_name}:{privilege}")
    forbidden = forbidden_checks()
    for _kind, object_name, privilege in forbidden:
        try:
            held = conn.execute(
                text("SELECT has_table_privilege(current_user, CAST(:object AS regclass), :privilege)"),
                {"object": object_name, "privilege": privilege},
            ).scalar()
        except Exception:  # the table is absent, so the privilege cannot be held
            continue
        if held:
            missing.append(f"{object_name}:{privilege} (must be revoked)")
    if missing:
        return {
            "step": "privileges",
            "status": "error",
            "detail": {
                "role": role,
                "missing": missing,
                "hint": "python -m backend.scripts.init_runtime_privileges "
                "--admin-dsn <admin dsn> --runtime-role " + str(role),
            },
        }
    return {
        "step": "privileges",
        "status": "ok",
        "detail": {"role": role, "checked": len(required_checks()) + len(forbidden)},
    }


def _check_schema(conn) -> dict[str, Any]:
    required = {
        "public.system_settings": "settings registry",
        "public.tenant_configurations": "tenant overrides",
        "outbox.outbox_events": "event outbox",
        "app.consumer_dedup_log": "consumer dedup log",
    }
    present = {
        name: conn.execute(text("SELECT to_regclass(:name)"), {"name": name}).scalar()
        for name in required
    }
    missing = [name for name, found in present.items() if found is None]
    return {
        "step": "schema",
        "status": "error" if missing else "ok",
        "detail": {"missing": missing} if missing else {"tables": sorted(required)},
    }


def _check_partitions(conn, effective: dict[str, Any], apply: bool) -> dict[str, Any]:
    months_ahead = int(effective["retention.outbox_partition_months"])
    created = conn.execute(
        text("SELECT outbox.fn_ensure_partitions(:months)"), {"months": min(months_ahead, 12)}
    ).scalar()
    return {
        "step": "partitions",
        "status": "ok",
        "detail": {
            "created_partitions": created,
            "applied": apply,
            "note": "dry-run rolled back" if not apply else "committed",
        },
    }


def _check_dedup(conn, effective: dict[str, Any], apply: bool) -> dict[str, Any]:
    days = int(effective["retention.outbox_dedup_days"])
    params = {"days": days}
    stale = conn.execute(
        text(
            "SELECT count(*) FROM app.consumer_dedup_log "
            "WHERE processed_at < clock_timestamp() - (INTERVAL '1 day' * :days)"
        ),
        params,
    ).scalar()
    deleted = 0
    if apply and stale:
        deleted = conn.execute(
            text(
                "DELETE FROM app.consumer_dedup_log "
                "WHERE processed_at < clock_timestamp() - (INTERVAL '1 day' * :days)"
            ),
            params,
        ).rowcount
    return {
        "step": "dedup",
        "status": "ok",
        "detail": {"retention_days": days, "stale_rows": int(stale), "deleted": int(deleted or 0)},
    }


def _check_retire(conn, effective: dict[str, Any]) -> dict[str, Any]:
    months = int(effective["retention.outbox_partition_months"])
    rows = conn.execute(
        text(
            "SELECT c.relname FROM pg_inherits i "
            "JOIN pg_class c ON c.oid = i.inhrelid "
            "JOIN pg_class p ON p.oid = i.inhparent "
            "WHERE p.oid = 'outbox.outbox_events'::regclass "
            "AND substring(c.relname from 'y(\\d{4})m(\\d{2})') IS NOT NULL "
            "AND make_date("
            "  substring(c.relname from 'y(\\d{4})m(\\d{2})')::int,"
            "  substring(c.relname from 'y\\d{4}m(\\d{2})')::int, 1"
            ") < date_trunc('month', clock_timestamp()) - (:months || ' months')::interval"
        ),
        {"months": months},
    ).scalars().all()
    return {
        "step": "retire",
        "status": "blocked",
        "detail": {
            "retention_months": months,
            "candidates": list(rows),
            "reason": "DEF-P06F-OUTBOX-MAINT-001: fn_retire_partition не объявлена исправной; "
            "удаление не выполняется до решения Owner (A/B)",
        },
    }


def _check_reconciler(effective: dict[str, Any]) -> dict[str, Any]:
    bucket = getattr(settings, "S3_BUCKET", "") or ""
    if not bucket:
        return {
            "step": "reconciler",
            "status": "skipped",
            "detail": {"reason": "object storage is not configured (S3_BUCKET empty)"},
        }
    return {
        "step": "reconciler",
        "status": "skipped",
        "detail": {
            "reason": "run `python -m backend.infrastructure.storage.reconciler --dry-run` directly",
            "grace_hours": int(effective["retention.orphan_grace_hours"]),
            "eligible_days": int(effective["retention.orphan_storage_days"]),
        },
    }


def build_report(dsn: str, *, apply: bool) -> dict[str, Any]:
    report: dict[str, Any] = {
        "mode": "apply" if apply else "dry-run",
        "steps": [],
    }

    engine = create_engine(dsn, future=True)
    try:
        with engine.connect() as conn:
            report["steps"].append(_check_privileges(conn))
    finally:
        engine.dispose()
    if report["steps"][0]["status"] == "error":
        report["failed"] = ["privileges"]
        report["ok"] = False
        return report

    try:
        effective = load_effective_settings_sync(dsn)
    except PermissionError as exc:
        report["steps"].append(
            {
                "step": "settings",
                "status": "error",
                "detail": {
                    "error": str(exc),
                    "hint": "python -m backend.scripts.init_runtime_privileges "
                    "--admin-dsn <admin dsn>",
                },
            }
        )
        report["failed"] = [s["step"] for s in report["steps"] if s["status"] == "error"]
        report["ok"] = False
        return report
    report["steps"].append(_check_settings(effective))

    engine = create_engine(dsn, future=True)
    try:
        with engine.connect() as conn:
            trans = conn.begin()
            try:
                schema = _check_schema(conn)
                report["steps"].append(schema)
                if schema["status"] == "error":
                    trans.rollback()
                    report["steps"].append(_check_reconciler(effective))
                    report["failed"] = [s["step"] for s in report["steps"] if s["status"] == "error"]
                    report["ok"] = False
                    return report
                report["steps"].append(_check_partitions(conn, effective, apply))
                report["steps"].append(_check_dedup(conn, effective, apply))
                report["steps"].append(_check_retire(conn, effective))
                report["steps"].append(_check_sla_scan_schedule(conn))
                if apply:
                    trans.commit()
                else:
                    trans.rollback()
            except Exception as exc:  # noqa: BLE001 - report, never crash silently
                trans.rollback()
                report["steps"].append(
                    {"step": "database", "status": "error", "detail": {"error": str(exc)}}
                )
    finally:
        engine.dispose()

    report["steps"].append(_check_reconciler(effective))
    report["failed"] = [s["step"] for s in report["steps"] if s["status"] == "error"]
    report["ok"] = not report["failed"]
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dsn", default=None, help="Override DATABASE_SYNC_URL (never logged)")
    parser.add_argument("--apply", action="store_true", help="Perform changes (default: dry-run)")
    parser.add_argument("--json", action="store_true", help="Print the report as JSON")
    parser.add_argument(
        "--allow-production-dsn",
        action="store_true",
        help="Permit --apply against a DSN that looks like production",
    )
    args = parser.parse_args(argv)

    dsn = _dsn(args)
    if args.apply and _looks_production(dsn) and not args.allow_production_dsn:
        print("REFUSED: --apply on a DSN that looks like production", file=sys.stderr)
        return 2

    report = build_report(dsn, apply=args.apply)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"automation check — mode={report['mode']}")
        for step in report["steps"]:
            print(f"  [{step['status']:>7}] {step['step']}: {json.dumps(step['detail'], ensure_ascii=False, default=str)}")
        print("RESULT:", "OK" if report["ok"] else f"FAILED {report['failed']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
