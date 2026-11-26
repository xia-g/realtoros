#!/usr/bin/env python3
"""
Standalone Accounting Worker Entrypoint

This module provides a standalone worker process for accounting event processing.
It does NOT start FastAPI or expose an HTTP listener.

Usage:
    python -m backend.accounting.orchestrator.run_worker

Environment variables required:
    DATABASE_URL - Async connection string (postgresql+asyncpg://...)
    DATABASE_SYNC_URL - Sync connection string (postgresql://...)

Optional environment variables:
    CANARY_BATCH_ID - If set, only process synthetic events matching this exact batch ID (UUID format)
    MAX_TOTAL_EVENTS - Maximum unique events to process (default: unlimited)
    BATCH_SIZE - Events per claim batch (default: 15)
    POLL_INTERVAL_SEC - Polling interval when idle (default: 5.0)
    DRAIN_ENABLED - Enable backlog drain (default: false for canary)
    SHUTDOWN_TIMEOUT_SEC - Graceful shutdown timeout (default: 10.0)
"""

from __future__ import annotations

import asyncio
import os
import signal
import sys
from datetime import datetime, timezone

from backend.accounting.orchestrator.db import get_worker_pool, release_worker_pool
from backend.accounting.orchestrator.supervisor import WorkerSupervisor
from backend.config import Settings
from backend.accounting.orchestrator.uuid_utils import validate_canary_batch_id_str


def validate_dsn(dsn: str, expected_host: str, expected_port: str, expected_db: str) -> None:
    """Validate that DSN resolves to the expected database target."""
    from urllib.parse import urlparse, parse_qs

    parsed = urlparse(dsn)
    query = parse_qs(parsed.query)

    actual_host = query.get("host", [""])[0] or parsed.hostname or ""
    actual_port = query.get("port", [""])[0] or (str(parsed.port) if parsed.port else "")
    actual_db = parsed.path.lstrip("/") if parsed.path else ""

    if actual_host != expected_host:
        raise ValueError(f"DSN host mismatch: expected {expected_host}, got {actual_host}")
    if actual_port != expected_port:
        raise ValueError(f"DSN port mismatch: expected {expected_port}, got {actual_port}")
    if actual_db != expected_db:
        raise ValueError(f"DSN database mismatch: expected {expected_db}, got {actual_db}")


def validate_environment() -> tuple[str, str, str | None, int, int, float, bool, float]:
    """Validate all required environment variables and return parsed config."""
    # Required DSNs
    database_url = os.environ.get("DATABASE_URL")
    database_sync_url = os.environ.get("DATABASE_SYNC_URL")

    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is required")
    if not database_sync_url:
        raise RuntimeError("DATABASE_SYNC_URL environment variable is required")

    # Validate DSNs point to authorized staging instance
    expected_host = "/tmp/hermes-p03-pg-GedB/sock"
    expected_port = "55450"
    expected_db = "realtoros_mig"

    validate_dsn(database_url, expected_host, expected_port, expected_db)
    validate_dsn(database_sync_url, expected_host, expected_port, expected_db)

    # Optional canary batch ID - validate UUID format
    canary_batch_id_raw = os.environ.get("CANARY_BATCH_ID")
    canary_batch_id = None
    if canary_batch_id_raw:
        try:
            canary_batch_id = str(validate_canary_batch_id_str(canary_batch_id_raw))
        except ValueError as e:
            raise ValueError(f"Invalid CANARY_BATCH_ID: {e}")

    # Optional runtime limits
    max_total_events = int(os.environ.get("MAX_TOTAL_EVENTS", "0"))  # 0 = unlimited
    batch_size = int(os.environ.get("BATCH_SIZE", "15"))
    poll_interval = float(os.environ.get("POLL_INTERVAL_SEC", "5.0"))
    drain_enabled = os.environ.get("DRAIN_ENABLED", "false").lower() in ("true", "1", "yes")
    shutdown_timeout = float(os.environ.get("SHUTDOWN_TIMEOUT_SEC", "10.0"))

    # Validate limits
    if batch_size < 1 or batch_size > 500:
        raise ValueError(f"BATCH_SIZE must be between 1 and 500, got {batch_size}")
    if poll_interval < 0.5 or poll_interval > 60.0:
        raise ValueError(f"POLL_INTERVAL_SEC must be between 0.5 and 60.0, got {poll_interval}")
    if shutdown_timeout < 2.0 or shutdown_timeout > 60.0:
        raise ValueError(f"SHUTDOWN_TIMEOUT_SEC must be between 2.0 and 60.0, got {shutdown_timeout}")

    return (
        database_url,
        database_sync_url,
        canary_batch_id,
        max_total_events,
        batch_size,
        poll_interval,
        drain_enabled,
        shutdown_timeout,
    )


async def run_worker() -> int:
    """Main worker entrypoint. Returns exit code."""
    try:
        (database_url, database_sync_url, canary_batch_id, max_total_events,
         batch_size, poll_interval, drain_enabled, shutdown_timeout) = validate_environment()

        # Set environment for the worker process
        os.environ["DATABASE_URL"] = database_url
        os.environ["DATABASE_SYNC_URL"] = database_sync_url
        os.environ["ACCOUNTING_WORKERS_ENABLED"] = "true"
        os.environ["ACCOUNTING_WORKERS_BATCH_SIZE"] = str(batch_size)
        os.environ["ACCOUNTING_WORKERS_POLL_INTERVAL_SEC"] = str(poll_interval)
        os.environ["ACCOUNTING_WORKERS_DRAIN_ENABLED"] = "true" if drain_enabled else "false"

        if canary_batch_id:
            print(f"[WORKER] Starting in CANARY mode for batch: {canary_batch_id}")
        else:
            print("[WORKER] Starting in NORMAL mode (excluding synthetic events)")

        if max_total_events > 0:
            print(f"[WORKER] Max total events limit: {max_total_events}")

        # Warm up the worker pool and validate connection
        pool = await get_worker_pool()
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        print("[WORKER] Database connection validated")

        # Create supervisor with settings
        settings = Settings()
        supervisor = WorkerSupervisor(settings)

        # Override loop configs if canary mode
        if canary_batch_id:
            for name, loop in supervisor.loops.items():
                loop.batch_size = batch_size
                loop.interval_sec = poll_interval
                loop.drain_enabled = drain_enabled
                # Store canary batch ID for claim functions to use
                loop.canary_batch_id = canary_batch_id

        # If max_total_events is set, wrap the loops to enforce it
        if max_total_events > 0:
            original_run = supervisor.loops["recognition"].run
            event_count = {"total": 0}

            async def limited_run(stop_event):
                while not stop_event.is_set() and event_count["total"] < max_total_events:
                    await original_run(stop_event)

            # We need to track events across all loops; simpler approach:
            # Just stop the supervisor after max_total_events is reached
            async def monitor_limit():
                while not supervisor._stopped:
                    # Check health snapshot for processed counts
                    health = await supervisor.health_snapshot()
                    total_processed = sum(
                        loop_data.get("processed_count", 0)
                        for loop_data in health.get("loops", {}).values()
                    )
                    if total_processed >= max_total_events:
                        print(f"[WORKER] Reached max_total_events={max_total_events}, initiating shutdown")
                        await supervisor.stop(timeout=shutdown_timeout)
                        break
                    await asyncio.sleep(1.0)

            monitor_task = asyncio.create_task(monitor_limit())

        # Signal handling
        shutdown_event = asyncio.Event()

        def signal_handler(sig, frame):
            print(f"[WORKER] Received signal {sig}, initiating graceful shutdown")
            shutdown_event.set()

        signal.signal(signal.SIGTERM, signal_handler)
        signal.signal(signal.SIGINT, signal_handler)

        # Start supervisor
        await supervisor.start()
        print("[WORKER] Supervisor started")

        # Wait for shutdown signal or limit reached
        try:
            await shutdown_event.wait()
        except asyncio.CancelledError:
            pass

        # Graceful shutdown
        print("[WORKER] Stopping supervisor...")
        await supervisor.stop(timeout=shutdown_timeout)
        print("[WORKER] Supervisor stopped")

        # Ensure pool is released
        await release_worker_pool()
        print("[WORKER] Worker pool released")

        return 0

    except ValueError as e:
        print(f"[WORKER] Configuration error: {e}", file=sys.stderr)
        return 1
    except RuntimeError as e:
        print(f"[WORKER] Runtime error: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"[WORKER] Unexpected error: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 3


def main() -> None:
    """Synchronous entrypoint."""
    exit_code = asyncio.run(run_worker())
    sys.exit(exit_code)


if __name__ == "__main__":
    main()