#!/usr/bin/env python3
"""
Idempotency Verification for Canary Events

Verifies that a synthetic accounting event was processed correctly:
- Event identity and canary batch identity
- Synthetic marker present
- Recognition state
- Decision existence and count
- Terminal state
- No unexpected duplicate decisions

This module does NOT create, update, replay, or recalculate anything.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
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


def validate_environment() -> tuple[str, str]:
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

    return database_url, database_sync_url


async def verify_decision(conn: asyncpg.Connection, event_id: str, canary_batch_id: str | None = None) -> dict:
    """
    Verify the processing outcome for a canary event.

    Returns dict with verification results.
    """
    # Fetch event with all relevant fields
    event = await conn.fetchrow(
        """SELECT id, company_id, batch_id, event_type, event_date, amount, currency,
                  source_system, source_type, source_id, event_fingerprint,
                  recognition_status, is_tax_relevant, requires_review, description,
                  version, is_current, current_decision_id, decision_state,
                  processing_state, next_retry_at, attempt_count, last_error,
                  created_at, updated_at, is_synthetic, canary_batch_id
           FROM accounting.accounting_event
           WHERE id = $1 AND is_current = true""",
        uuid.UUID(event_id),
    )

    if not event:
        return {
            "success": False,
            "error": f"Event {event_id} not found or not current",
            "event_found": False,
        }

    # Verify canary batch if provided
    if canary_batch_id and str(event["canary_batch_id"]) != canary_batch_id:
        return {
            "success": False,
            "error": f"Event canary_batch_id mismatch: expected {canary_batch_id}, got {event['canary_batch_id']}",
            "event_found": True,
        }

    # Verify synthetic marker
    if not event["is_synthetic"]:
        return {
            "success": False,
            "error": "Event is not marked as synthetic (is_synthetic = false)",
            "event_found": True,
        }

    # Fetch recognition snapshot
    snapshot = await conn.fetchrow(
        """SELECT id, snapshot_version, inputs_json, created_at
           FROM accounting.recognition_snapshot
           WHERE event_id = $1
           ORDER BY snapshot_version DESC LIMIT 1""",
        event["id"],
    )

    # Fetch decisions
    decisions = await conn.fetch(
        """SELECT id, decision_version, ruleset_version, policy_version,
                  included, reason, manual_override, override_by, superseded_at, created_at
           FROM accounting.accounting_decision
           WHERE event_id = $1 AND superseded_at IS NULL
           ORDER BY decision_version""",
        event["id"],
    )

    # Fetch event_document links
    event_docs = await conn.fetch(
        """SELECT event_id, document_id, role, added_at
           FROM accounting.event_document
           WHERE event_id = $1""",
        event["id"],
    )

    # Build verification result
    result = {
        "success": True,
        "event_found": True,
        "event": {
            "id": str(event["id"]),
            "company_id": str(event["company_id"]),
            "batch_id": str(event["batch_id"]),
            "event_type": event["event_type"],
            "event_date": event["event_date"].isoformat() if event["event_date"] else None,
            "amount": str(event["amount"]),
            "currency": event["currency"],
            "source_system": event["source_system"],
            "source_type": event["source_type"],
            "source_id": event["source_id"],
            "event_fingerprint": event["event_fingerprint"],
            "recognition_status": event["recognition_status"],
            "is_tax_relevant": event["is_tax_relevant"],
            "requires_review": event["requires_review"],
            "version": event["version"],
            "is_current": event["is_current"],
            "decision_state": event["decision_state"],
            "processing_state": event["processing_state"],
            "next_retry_at": event["next_retry_at"].isoformat() if event["next_retry_at"] else None,
            "attempt_count": event["attempt_count"],
            "last_error": event["last_error"],
            "created_at": event["created_at"].isoformat() if event["created_at"] else None,
            "updated_at": event["updated_at"].isoformat() if event["updated_at"] else None,
            "is_synthetic": event["is_synthetic"],
            "canary_batch_id": str(event["canary_batch_id"]) if event["canary_batch_id"] else None,
        },
        "recognition": {
            "snapshot_exists": snapshot is not None,
            "snapshot_version": snapshot["snapshot_version"] if snapshot else None,
            "snapshot_created_at": snapshot["created_at"].isoformat() if snapshot else None,
        },
        "decisions": [
            {
                "id": str(d["id"]),
                "decision_version": d["decision_version"],
                "ruleset_version": d["ruleset_version"],
                "policy_version": d["policy_version"],
                "included": d["included"],
                "reason": d["reason"],
                "manual_override": d["manual_override"],
                "superseded_at": d["superseded_at"].isoformat() if d["superseded_at"] else None,
                "created_at": d["created_at"].isoformat() if d["created_at"] else None,
            }
            for d in decisions
        ],
        "event_documents": [
            {
                "event_id": str(d["event_id"]),
                "document_id": str(d["document_id"]),
                "role": d["role"],
                "added_at": d["added_at"].isoformat() if d["added_at"] else None,
            }
            for d in event_docs
        ],
        "checks": {},
    }

    # Run verification checks
    checks = result["checks"]

    # Check 1: Exactly one decision exists (no duplicates)
    checks["exactly_one_decision"] = len(decisions) == 1
    if len(decisions) != 1:
        checks["exactly_one_decision_detail"] = f"Expected 1 decision, found {len(decisions)}"

    # Check 2: Event is in terminal state (done)
    checks["terminal_state"] = event["processing_state"] == "done"
    if not checks["terminal_state"]:
        checks["terminal_state_detail"] = f"Processing state is {event['processing_state']}, expected 'done'"

    # Check 3: Decision state is included/excluded/review (not pending)
    checks["decision_finalized"] = event["decision_state"] in ("included", "excluded", "review_required")
    if not checks["decision_finalized"]:
        checks["decision_finalized_detail"] = f"Decision state is {event['decision_state']}"

    # Check 4: No retries occurred (attempt_count == 0)
    checks["no_retries"] = event["attempt_count"] == 0
    if not checks["no_retries"]:
        checks["no_retries_detail"] = f"Attempt count is {event['attempt_count']}"

    # Check 5: Recognition completed (if recognition snapshot exists)
    checks["recognition_completed"] = snapshot is not None
    if not checks["recognition_completed"]:
        checks["recognition_completed_detail"] = "No recognition snapshot found"

    # Check 6: Synthetic marker and canary batch identity
    checks["is_synthetic"] = event["is_synthetic"] is True
    if canary_batch_id:
        checks["canary_batch_match"] = str(event["canary_batch_id"]) == canary_batch_id
        if not checks["canary_batch_match"]:
            checks["canary_batch_match_detail"] = f"Expected {canary_batch_id}, got {event['canary_batch_id']}"

    # Check 7: No DLQ entry (next_retry_at should be null, but processing_state done)
    checks["not_in_dlq"] = event["processing_state"] != "failed" or event["next_retry_at"] is not None

    # Overall success
    all_checks = all(v for k, v in checks.items() if isinstance(v, bool))
    result["success"] = all_checks

    return result


async def main_async(args) -> int:
    """Async main logic."""
    try:
        database_url, database_sync_url = validate_environment()

        if not args.event_id:
            print("ERROR: --event-id is required", file=sys.stderr)
            return 1

        canonical_batch_id = None
        if args.canary_batch_id:
            try:
                canonical_batch_id = str(validate_canary_batch_id_str(args.canary_batch_id))
            except ValueError as e:
                print(f"ERROR: {e}", file=sys.stderr)
                return 2

        conn = await asyncpg.connect(database_sync_url)
        try:
            result = await verify_decision(conn, args.event_id, canonical_batch_id)
        finally:
            await conn.close()

        # Output results
        if args.json:
            print(json.dumps(result, indent=2, default=str))
        else:
            print(f"VERIFICATION RESULT: {'PASS' if result['success'] else 'FAIL'}")
            print(f"Event found: {result['event_found']}")
            if result['event_found']:
                ev = result['event']
                print(f"  Event ID: {ev['id']}")
                print(f"  Event type: {ev['event_type']}")
                print(f"  Amount: {ev['amount']} {ev['currency']}")
                print(f"  Processing state: {ev['processing_state']}")
                print(f"  Decision state: {ev['decision_state']}")
                print(f"  Is synthetic: {ev['is_synthetic']}")
                print(f"  Canary batch ID: {ev['canary_batch_id']}")
                print(f"  Decisions found: {len(result['decisions'])}")
                print(f"  Recognition snapshot: {'YES' if result['recognition']['snapshot_exists'] else 'NO'}")

                print("\nChecks:")
                for check, passed in result['checks'].items():
                    if isinstance(passed, bool):
                        status = "✓" if passed else "✗"
                        print(f"  {status} {check}")
                        if not passed and f"{check}_detail" in result['checks']:
                            print(f"      → {result['checks'][f'{check}_detail']}")

        return 0 if result['success'] else 1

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
        description="Verify idempotency and processing outcome for a canary accounting event",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Verify a canary event
  python -m backend.accounting.orchestrator.verify_decision \
      --event-id 123e4567-e89b-12d3-a456-426614174000 \
      --canary-batch-id canary-20261119-001

  # JSON output for automation
  python -m backend.accounting.orchestrator.verify_decision \
      --event-id 123e4567-e89b-12d3-a456-426614174000 \
      --json
        """
    )
    parser.add_argument("--event-id", required=True, help="Event UUID to verify")
    parser.add_argument("--canary-batch-id", help="Expected canary batch ID")
    parser.add_argument("--json", action="store_true", help="Output full JSON result")

    args = parser.parse_args()
    import asyncio
    exit_code = asyncio.run(main_async(args))
    sys.exit(exit_code)


if __name__ == "__main__":
    import asyncio
    import uuid
    main()