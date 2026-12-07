"""Admin-executor for the canonical SLA scan schedule row (P6b, WI-2).

Why a separate executor: ``automation.automation_schedules`` is a system table,
not a tenant-scoped one, and the runtime role holds exactly ``USAGE`` on schema
``automation`` plus ``SELECT`` on that table (Owner decision 2026-12-07).
Creating the canonical row or flipping ``is_active`` is a write, so it is a
deliberate administrative step run with an admin DSN as a deploy step — the
runtime never writes to the table, and the startup lifespan only reads it
(``verify_sla_scan_schedule``).

Usage:
    python -m backend.scripts.apply_sla_scan_schedule --dsn <admin dsn>          # show, change nothing
    python -m backend.scripts.apply_sla_scan_schedule --dsn <admin dsn> --apply  # create / CAS flip

Exit codes: 0 = row matches the desired state; 1 = still mismatched; 2 = refused.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from backend.config import settings
from backend.infrastructure.automation.runtime_composition import (
    ProductionAutomationConfig,
)
from backend.infrastructure.automation.repositories.schedule_repository import (
    SQLAlchemyAutomationScheduleRepository,
)
from backend.services.automation.system_schedules import (
    SlaScanRuntimeFlags,
    bootstrap_sla_scan_schedule,
    verify_sla_scan_schedule,
)


def build_flags() -> SlaScanRuntimeFlags:
    """The same flag matrix the runtime uses (dependency-matrix gated)."""
    config = ProductionAutomationConfig.from_settings(settings)
    return SlaScanRuntimeFlags(
        scheduler_enabled=config.scheduler_enabled,
        leader_election_enabled=config.leader_election_enabled,
        reconciliation_enabled=config.reconciliation_enabled,
        claiming_enabled=config.claiming_enabled,
        execution_enabled=config.execution_enabled,
        recovery_enabled=config.recovery_enabled,
        sla_scan_enabled=config.sla_scan_enabled,
        sla_breach_consumer_enabled=config.sla_breach_consumer_enabled,
    )


async def run(dsn: str, *, apply: bool) -> dict[str, object]:
    flags = build_flags()
    engine = create_async_engine(dsn, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            repository = SQLAlchemyAutomationScheduleRepository(session)
            before = await verify_sla_scan_schedule(repository, flags=flags)
            report: dict[str, object] = {
                "before": {
                    "exists": before.exists,
                    "is_active": before.is_active,
                    "desired_active": before.desired_active,
                    "blocked": before.blocked,
                    "admin_action_required": before.admin_action_required,
                },
                "applied": False,
            }
            if apply:
                result = await bootstrap_sla_scan_schedule(repository, flags=flags)
                await session.commit()
                report["applied"] = True
                report["bootstrap"] = {
                    "created": result.created,
                    "activated": result.activated,
                    "deactivated": result.deactivated,
                    "unchanged": result.unchanged,
                    "blocked": result.blocked,
                    "is_active": result.is_active,
                }
            after = await verify_sla_scan_schedule(repository, flags=flags)
            report["after"] = {
                "exists": after.exists,
                "is_active": after.is_active,
                "desired_active": after.desired_active,
            }
            report["ok"] = not after.admin_action_required
            return report
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create/flip the canonical SLA scan schedule row (admin path)."
    )
    parser.add_argument("--dsn", required=True, help="admin DSN (never logged)")
    parser.add_argument("--apply", action="store_true", help="write; without it nothing changes")
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    args = parser.parse_args(argv)

    report = asyncio.run(run(args.dsn, apply=args.apply))

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        before = report["before"]
        print(f"sla_scan_schedule — exists={before['exists']} is_active={before['is_active']}"
              f" desired_active={before['desired_active']} blocked={before['blocked']}")
        if report["applied"]:
            b = report["bootstrap"]
            print("applied: " + ", ".join(f"{k}={v}" for k, v in b.items()))
        elif before["admin_action_required"]:
            print("no change (pass --apply to reconcile)")
        print("RESULT:", "OK" if report["ok"] else "MISMATCH")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
