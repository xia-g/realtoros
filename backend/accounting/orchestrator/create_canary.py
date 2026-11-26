#!/usr/bin/env python3
"""Synthetic Canary Event Creation

Creates a deliberately synthetic accounting event for isolated canary testing.

This module does NOT:
- Call bank import
- Call the document bridge
- Modify public.document_intake
- Trigger external notifications, payments, exports, or integrations
- Create real business documents or deals

Usage:
    python -m backend.accounting.orchestrator.create_canary --company-id <UUID> --canary-batch-id <UUID> [--dry-run]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlparse, parse_qs

import asyncpg

from backend.config import settings
from backend.accounting.orchestrator.uuid_utils import validate_canary_batch_id_str


def validate_dsn(dsn: str, expected_host: str, expected_port: str, expected_db: str) -> None:
    """Validate that DSN resolves to the expected database target."""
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


def validate_environment() -> tuple[str, str, str]:
    """Validate required environment variables for DSNs."""
    database_url = os.environ.get("DATABASE_URL")
    database_sync_url = os.environ.get("DATABASE_SYNC_URL")

    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is required")
    if not database_sync_url:
        raise RuntimeError("DATABASE_SYNC_URL environment variable is required")

    expected_host = "/tmp/hermes-p03-pg-GedB/sock"
    expected_port = "55450"
    expected_db = "realtoros_mig"

    validate_dsn(database_url, expected_host, expected_port, expected_db)
    validate_dsn(database_sync_url, expected_host, expected_port, expected_db)

    return database_url, database_sync_url, expected_db


async def create_canary_event(
    conn: asyncpg.Connection,
    company_id: str,
    canary_batch_id: str,
    event_type: str = "bank_inflow",
    amount: Decimal = Decimal("1000.00"),
    currency: str = "RUB",
    event_date: datetime | None = None,
    source_type: str = "canary",
    source_id: str | None = None,
    description: str = "Synthetic canary event for worker testing",
) -> dict:
    """
    Create a synthetic accounting event with canary metadata.

    Uses atomic INSERT ... ON CONFLICT on event_identity_reservation for
    exactly-once semantics, combined with retry-on-UniqueViolation for the
    partition-level source_id unique constraint. All operations run in a
    single transaction per attempt.

    Returns dict with event_id, event_fingerprint, batch_id.
    """

    event_id = uuid.uuid4()
    batch_id = uuid.uuid4()

    if event_date is None:
        event_date = datetime.now(timezone.utc)

    if source_id is None:
        source_id = f"canary-{canary_batch_id}-{event_id.hex[:8]}"

    # Deterministic fingerprint for idempotency.
    # source_id is the canonical identity key — event_date is NOT included
    # because concurrent calls with the same source_id must share a fingerprint
    # even when they execute at different microseconds.
    fingerprint_raw = f"{company_id}:{event_type}:{amount}:{source_id}:{canary_batch_id}"
    event_fingerprint = hashlib.sha256(fingerprint_raw.encode("utf-8")).hexdigest()

    scope = f"canary:{canary_batch_id}"

    async def _lookup_existing() -> dict | None:
        return await conn.fetchrow(
            """SELECT id, event_fingerprint, canary_batch_id, batch_id
               FROM accounting.accounting_event
               WHERE company_id = $1 AND event_fingerprint = $2 AND is_current = true
               AND is_synthetic = true AND canary_batch_id = $3""",
            uuid.UUID(company_id), event_fingerprint, uuid.UUID(canary_batch_id),
        )

    async def _resolve_existing(existing) -> dict:
        return {
            "event_id": str(existing["id"]),
            "event_fingerprint": existing["event_fingerprint"],
            "batch_id": str(existing["batch_id"]),
            "canary_batch_id": str(existing["canary_batch_id"]),
            "idempotent": True,
        }

    async def _create_event_once() -> dict:
        """Attempt creation once within a transaction."""
        # Check if an event with this source_id already exists
        existing_by_source = await conn.fetchrow(
            """SELECT id, event_fingerprint, canary_batch_id, batch_id
               FROM accounting.accounting_event
               WHERE company_id = $1 AND source_system = 'canary' AND source_type = $2
                 AND source_id = $3 AND is_current = true AND is_synthetic = true""",
            uuid.UUID(company_id), source_type, source_id,
        )

        if existing_by_source:
            return await _resolve_existing(existing_by_source)

        # Atomic identity reservation — ON CONFLICT DO NOTHING returns no row
        # if a reservation for (fingerprint, scope) already exists
        reservation = await conn.fetchrow(
            """INSERT INTO accounting.event_identity_reservation
               (reservation_id, event_fingerprint, scope, event_id)
               VALUES ($1, $2, $3, $4)
               ON CONFLICT (event_fingerprint, scope) DO NOTHING
               RETURNING reservation_id, event_fingerprint, scope""",
            uuid.uuid4(), event_fingerprint, scope, event_id,
        )

        if reservation is None:
            # Lost the reservation race — event may already exist
            existing = await _lookup_existing()
            if existing:
                return await _resolve_existing(existing)
            # Winner hasn't committed yet — signal retry needed
            return {
                "event_id": str(event_id),
                "event_fingerprint": event_fingerprint,
                "batch_id": str(batch_id),
                "canary_batch_id": canary_batch_id,
                "idempotent": False,
                "error": "reservation_conflict_retry",
            }

        # Reservation acquired — proceed with event insertion
        await conn.execute(
            """INSERT INTO accounting.accounting_batch
               (id, company_id, source, external_batch_key, status, created_at, started_at, completed_at)
               VALUES ($1, $2, 'canary', $3, 'completed'::accounting.batch_status, now(), now(), now())""",
            batch_id, uuid.UUID(company_id), f"canary_{canary_batch_id}",
        )

        await conn.execute(
            """INSERT INTO accounting.accounting_event
               (id, company_id, batch_id, event_type, event_date, amount, currency,
                source_system, source_type, source_id, event_fingerprint,
                recognition_status, is_tax_relevant, requires_review, description,
                version, is_current, decision_state, processing_state, created_at, updated_at,
                is_synthetic, canary_batch_id)
               VALUES ($1, $2, $3, $4::accounting.event_type, $5, $6, $7,
                       'canary', $8, $9, $10,
                       'pending'::accounting.recognition_status, false, false, $11,
                       1, true, 'pending'::accounting.decision_state, 'new'::accounting.processing_state, now(), now(),
                       true, $12)""",
            event_id,
            uuid.UUID(company_id),
            batch_id,
            event_type,
            event_date,
            amount,
            currency,
            source_type,
            source_id,
            event_fingerprint,
            description,
            uuid.UUID(canary_batch_id),
        )

        await conn.execute(
            """INSERT INTO accounting.recognition_snapshot
               (id, event_id, snapshot_version, inputs_json, created_at)
               VALUES ($1, $2, 1, $3::jsonb, now())""",
            uuid.uuid4(),
            event_id,
            '{"event": {"id": "' + str(event_id) + '", "event_type": "' + event_type + '", "event_date": "' + event_date.isoformat() + '", "amount": ' + str(amount) + ', "currency": "' + currency + '", "source_system": "canary", "source_type": "' + source_type + '", "source_id": "' + source_id + '"}, "documents": [], "transactions": [], "tax_regime": null, "tax_period": null, "snapshot_metadata": {"built_at": "' + datetime.now(timezone.utc).isoformat() + '", "event_version": 1}}',
        )

        return {
            "event_id": str(event_id),
            "event_fingerprint": event_fingerprint,
            "batch_id": str(batch_id),
            "canary_batch_id": canary_batch_id,
            "idempotent": False,
        }

    # Retry loop: each iteration starts a fresh transaction.
    # If UniqueViolationError on source_id (partition-level constraint),
    # the transaction is aborted; we roll back, sleep, and retry — finding
    # the existing event on retry.
    max_retries = 100
    retry_delay_ms = 5
    for attempt in range(max_retries):
        try:
            async with conn.transaction():
                result = await _create_event_once()
        except asyncpg.exceptions.PostgresError as exc:
            if getattr(exc, "sqlstate", None) != "23505":
                raise
            # Transaction rolled back by context manager; retry
            await asyncio.sleep(retry_delay_ms / 1000.0)
            continue

        # Losers got reservation_conflict_retry — winner hasn't committed yet.
        # Wait and retry with a fresh transaction.
        if result.get("error") == "reservation_conflict_retry":
            await asyncio.sleep(retry_delay_ms / 1000.0)
            continue

        return result

    # Exhausted retries — last attempt
    try:
        async with conn.transaction():
            return await _create_event_once()
    except asyncpg.exceptions.PostgresError as exc:
        if getattr(exc, "sqlstate", None) != "23505":
            raise
        existing = await _lookup_existing()
        if existing:
            return await _resolve_existing(existing)
        raise


async def main_async(args) -> int:
    """Async main logic."""
    try:
        database_url, database_sync_url, expected_db = validate_environment()

        if not args.company_id:
            print("ERROR: --company-id is required", file=sys.stderr)
            return 1
        if not args.canary_batch_id:
            print("ERROR: --canary-batch-id is required", file=sys.stderr)
            return 1

        try:
            canonical_batch_id = validate_canary_batch_id_str(args.canary_batch_id)
        except ValueError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2

        conn = await asyncpg.connect(database_sync_url)
        try:
            result = await create_canary_event(
                conn,
                company_id=args.company_id,
                canary_batch_id=canonical_batch_id,
                event_type=args.event_type,
                amount=Decimal(str(args.amount)),
                currency=args.currency,
                event_date=args.event_date,
                source_type=args.source_type,
                source_id=args.source_id,
                description=args.description,
            )

            if args.dry_run:
                print(f"DRY-RUN: Would create synthetic event:")
                print(f"  event_id: {result['event_id']}")
                print(f"  event_fingerprint: {result['event_fingerprint']}")
                print(f"  batch_id: {result['batch_id']}")
                print(f"  canary_batch_id: {result['canary_batch_id']}")
                print(f"  idempotent: {result['idempotent']}")
            else:
                print(f"CREATED: Synthetic accounting event")
                print(f"  event_id: {result['event_id']}")
                print(f"  event_fingerprint: {result['event_fingerprint']}")
                print(f"  batch_id: {result['batch_id']}")
                print(f"  canary_batch_id: {result['canary_batch_id']}")
                print(f"  idempotent: {result['idempotent']}")

            return 0

        except asyncpg.exceptions.UniqueViolationError:
            print("ERROR: Unique constraint violation (duplicate event)", file=sys.stderr)
            return 2
        finally:
            await conn.close()

    except RuntimeError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"Validation error: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"Unexpected error: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 3


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a synthetic canary accounting event",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  # Create a synthetic event (requires staging DSNs in environment)\n"
            "  python -m backend.accounting.orchestrator.create_canary \\\\\n"
            "      --company-id 123e4567-e89b-12d3-a456-426614174000 \\\\\n"
            "      --canary-batch-id 123e4567-e89b-12d3-a456-426614174000\n\n"
            "  # Dry-run (no writes, validates DSNs and logic)\n"
            "  python -m backend.accounting.orchestrator.create_canary \\\\\n"
            "      --company-id 123e4567-e89b-12d3-a456-426614174000 \\\\\n"
            "      --canary-batch-id 123e4567-e89b-12d3-a456-426614174000 \\\\\n"
            "      --dry-run\n\n"
            "  # Custom event type and amount\n"
            "  python -m backend.accounting.orchestrator.create_canary \\\\\n"
            "      --company-id 123e4567-e89b-12d3-a456-426614174000 \\\\\n"
            "      --canary-batch-id 123e4567-e89b-12d3-a456-426614174000 \\\\\n"
            "      --event-type sale --amount 5000000"
        ),
    )
    parser.add_argument("--company-id", required=True, help="Company UUID")
    parser.add_argument("--canary-batch-id", required=True, help="Canary batch identifier (UUID, exact match required for worker)")
    parser.add_argument("--event-type", default="bank_inflow", choices=["bank_inflow", "bank_outflow", "sale", "purchase", "client_payment", "agent_commission", "refund", "transfer", "manual"])
    parser.add_argument("--amount", type=float, default=1000.0, help="Event amount")
    parser.add_argument("--currency", default="RUB", help="Currency code (3 chars)")
    parser.add_argument("--event-date", type=lambda s: datetime.fromisoformat(s), help="Event date (ISO 8601)")
    parser.add_argument("--source-type", default="canary", help="Source type identifier")
    parser.add_argument("--source-id", help="Source ID (default: auto-generated)")
    parser.add_argument("--description", default="Synthetic canary event for worker testing", help="Event description")
    parser.add_argument("--dry-run", action="store_true", help="Validate and show what would be created without writing")

    args = parser.parse_args()
    exit_code = asyncio.run(main_async(args))
    sys.exit(exit_code)


if __name__ == "__main__":
    import asyncio
    from datetime import datetime
    from decimal import Decimal
    main()
