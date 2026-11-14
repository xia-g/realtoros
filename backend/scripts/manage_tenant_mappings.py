"""manage_tenant_mappings.py — Platform Operator CLI for tenant→company mapping provisioning.

Commands:
  map      Create an active mapping between a tenant (organization) and an accounting company.
  revoke   Soft-revoke an active mapping (sets status='revoked', revoked_at, revoked_by, revocation_reason).
  set-default  Atomically switch the active default company for a tenant.
  list     List all mappings for a tenant or all tenants.

Security:
- Only Platform Operator provisioning (no implicit privileges for accounting administrators).
- Explicit operator identity (operator_id) recorded on every operation.
- Audit provenance: operator_id, creation/update timestamps, revocation_reason.
- All operations are transactional.
- No hidden or automatic seed operations.
- Idempotent where appropriate (mapping already exists → no-op).
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from argparse import ArgumentParser, Namespace
from datetime import datetime, timezone

import asyncpg
from backend.accounting.db import get_dsn
from backend.accounting.services.onboarding import AccountingOnboardingService


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_uuid(value: str, field_name: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        print(f"ERROR: Invalid {field_name} UUID: {value!r}", file=sys.stderr)
        raise SystemExit(2) from exc


async def _connect() -> asyncpg.Connection:
    """Connect using the configured DSN.

    ``REALTOROS_CLI_DSN`` may override the application DSN so the CLI can be
    pointed at a disposable cluster during verification; unset in normal use.
    """
    dsn = os.environ.get("REALTOROS_CLI_DSN") or get_dsn()
    return await asyncpg.connect(dsn)


#: Canonical system-administrator role name (see backend/api/mcp_policy.py
#: MUTATION_ROLE and role_registry.V1_ROLE_CODES). The CLI reuses the
#: application role model — no parallel permission system is introduced.
ADMIN_ROLE_NAME = "admin"


async def _assert_operator_authorized(
    conn: asyncpg.Connection, operator_id: uuid.UUID
) -> None:
    """Fail closed unless ``operator_id`` is an active system administrator.

    Uses the canonical model: ``public.users`` (status='active', not soft-deleted)
    joined to ``public.roles`` by name == 'admin'. Any mismatch raises
    SystemExit(3) *before* the caller's transaction performs any mutation.
    """
    row = await conn.fetchrow(
        """
        SELECT u.id, u.status, u.deleted_at, r.name AS role_name
          FROM public.users u
          JOIN public.roles r ON r.id = u.role_id
         WHERE u.id = $1
        """,
        operator_id,
    )
    if row is None:
        print(
            f"ERROR: operator {operator_id} not found in public.users",
            file=sys.stderr,
        )
        raise SystemExit(3)
    if row["status"] != "active" or row["deleted_at"] is not None:
        print(
            f"ERROR: operator {operator_id} is not active "
            f"(status={row['status']!r}, deleted_at={row['deleted_at']!r})",
            file=sys.stderr,
        )
        raise SystemExit(3)
    if row["role_name"] != ADMIN_ROLE_NAME:
        print(
            f"ERROR: operator {operator_id} is not a system administrator "
            f"(role={row['role_name']!r}, required={ADMIN_ROLE_NAME!r})",
            file=sys.stderr,
        )
        raise SystemExit(3)


async def _lock_org_active_mappings(
    conn: asyncpg.Connection, organization_id: uuid.UUID
) -> list[asyncpg.Record]:
    """Lock every active mapping of an organization in a deterministic order.

    Taking the organisation-wide lock set (ordered by ``id``) means two
    concurrent default switches on *different* companies of the same tenant
    serialise instead of racing, and the fixed ordering prevents lock-order
    deadlocks between concurrent callers.
    """
    return await conn.fetch(
        """
        SELECT id, company_id, is_default
          FROM compliance.company_organization_mapping
         WHERE organization_id = $1
           AND status = 'active'
         ORDER BY id
           FOR UPDATE
        """,
        organization_id,
    )


async def cmd_map(args: Namespace) -> None:
    """Create or confirm an active tenant→company mapping."""
    operator_id = _validate_uuid(args.operator_id, "operator-id")
    organization_id = _validate_uuid(args.organization_id, "organization-id")
    company_id = _validate_uuid(args.company_id, "company-id")
    is_default = args.default

    conn = await _connect()
    try:
        async with conn.transaction():
            # Authorization precedes every mutation (Fix 4).
            await _assert_operator_authorized(conn, operator_id)

            # Verify tenant exists
            org = await conn.fetchval(
                "SELECT organization_id FROM compliance.organization_profiles WHERE organization_id = $1",
                organization_id,
            )
            if not org:
                print(f"ERROR: Organization {organization_id} not found in compliance.organization_profiles", file=sys.stderr)
                raise SystemExit(1)

            # Verify company exists
            company = await conn.fetchval(
                "SELECT id FROM public.companies WHERE id = $1",
                company_id,
            )
            if not company:
                print(f"ERROR: Company {company_id} not found in public.companies", file=sys.stderr)
                raise SystemExit(1)

            # Standardize lock ordering: acquire company advisory lock before
            # taking organization-wide active mapping row locks, matching the
            # lock sequence in AccountingOnboardingService to prevent deadlocks (40P01).
            await AccountingOnboardingService.acquire_company_lock(conn, company_id)

            # Fix 1: take the organisation-wide active mapping lock set.
            # Both map --default and set-default use this same protocol, so
            # concurrent default changes inside one tenant serialise.
            await _lock_org_active_mappings(conn, organization_id)

            # Check for existing mapping (any status)
            existing = await conn.fetchrow(
                """
                SELECT id, status, is_default
                FROM compliance.company_organization_mapping
                WHERE organization_id = $1 AND company_id = $2
                """,
                organization_id,
                company_id,
            )

            mapping_action = None
            if existing:
                if existing["status"] == "active" and not is_default:
                    mapping_action = f"INFO: Mapping already exists and is active (id={existing['id']})"
                elif existing["status"] == "active" and is_default and existing["is_default"]:
                    mapping_action = f"INFO: Mapping already exists as active default (id={existing['id']})"
                elif existing["status"] == "revoked":
                    await conn.execute(
                        """
                        UPDATE compliance.company_organization_mapping
                        SET status = 'active',
                            revoked_at = NULL,
                            revoked_by = NULL,
                            revocation_reason = NULL,
                            updated_at = $1,
                            is_default = $2
                        WHERE id = $3
                        """,
                        _now(),
                        is_default,
                        existing["id"],
                    )
                    # If setting as default, atomically unset other defaults for this org
                    if is_default:
                        await _unset_other_defaults(conn, organization_id, existing["id"])
                    mapping_action = f"INFO: Reactivated mapping (id={existing['id']}, default={is_default})"
                elif existing["status"] == "active" and is_default != existing["is_default"]:
                    await conn.execute(
                        """
                        UPDATE compliance.company_organization_mapping
                        SET is_default = $1, updated_at = $2
                        WHERE id = $3
                        """,
                        is_default,
                        _now(),
                        existing["id"],
                    )
                    if is_default:
                        await _unset_other_defaults(conn, organization_id, existing["id"])
                    mapping_action = f"INFO: Updated default flag for mapping (id={existing['id']}, default={is_default})"
            else:
                # If setting as default, atomically unset other defaults for this org
                if is_default:
                    await _unset_other_defaults(conn, organization_id, None)

                mapping_id = uuid.uuid4()
                await conn.execute(
                    """
                    INSERT INTO compliance.company_organization_mapping
                        (id, organization_id, company_id, is_default, status,
                         created_at, updated_at, created_by)
                    VALUES ($1, $2, $3, $4, 'active', $5, $5, $6)
                    """,
                    mapping_id,
                    organization_id,
                    company_id,
                    is_default,
                    _now(),
                    str(operator_id),
                )
                mapping_action = f"OK: Mapped organization {organization_id} → company {company_id} (id={mapping_id}, default={is_default})"

            # Guarantee accounting onboarding for the mapped company
            try:
                await AccountingOnboardingService.ensure_accounting_onboarding(
                    conn,
                    company_id=company_id,
                    organization_id=organization_id,
                    operator_id=operator_id,
                )
            except ValueError as exc:
                print(f"WARNING: Accounting onboarding deferred: {exc}", file=sys.stderr)

            if mapping_action:
                print(mapping_action)
    finally:
        await conn.close()


async def _unset_other_defaults(conn: asyncpg.Connection, organization_id: uuid.UUID, exclude_id: uuid.UUID | None) -> None:
    """Atomically unset is_default for all other active mappings of this organization."""
    if exclude_id is not None:
        await conn.execute(
            """
            UPDATE compliance.company_organization_mapping
            SET is_default = false, updated_at = $1
            WHERE organization_id = $2 AND status = 'active' AND is_default = true AND id <> $3
            """,
            _now(),
            organization_id,
            exclude_id,
        )
    else:
        await conn.execute(
            """
            UPDATE compliance.company_organization_mapping
            SET is_default = false, updated_at = $1
            WHERE organization_id = $2 AND status = 'active' AND is_default = true
            """,
            _now(),
            organization_id,
        )


async def cmd_revoke(args: Namespace) -> None:
    """Soft-revoke an active mapping."""
    operator_id = _validate_uuid(args.operator_id, "operator-id")
    organization_id = _validate_uuid(args.organization_id, "organization-id")
    company_id = _validate_uuid(args.company_id, "company-id")
    reason = args.reason

    if not reason or not reason.strip():
        print("ERROR: --reason is required for revocation", file=sys.stderr)
        raise SystemExit(2)

    conn = await _connect()
    try:
        async with conn.transaction():
            # Authorization precedes every mutation (Fix 4).
            await _assert_operator_authorized(conn, operator_id)

            # Organisation-wide lock set keeps revocation consistent with
            # concurrent default switches on this tenant (Fix 1).
            await _lock_org_active_mappings(conn, organization_id)

            row = await conn.fetchrow(
                """
                SELECT id, status, is_default
                FROM compliance.company_organization_mapping
                WHERE organization_id = $1 AND company_id = $2 AND status = 'active'
                """,
                organization_id,
                company_id,
            )
            if not row:
                print(f"ERROR: No active mapping found for organization {organization_id} → company {company_id}", file=sys.stderr)
                raise SystemExit(1)

            await conn.execute(
                """
                UPDATE compliance.company_organization_mapping
                SET status = 'revoked',
                    revoked_at = $1,
                    revoked_by = $2,
                    revocation_reason = $3,
                    updated_at = $1,
                    is_default = false
                WHERE id = $4
                """,
                _now(),
                str(operator_id),
                reason.strip(),
                row["id"],
            )
            print(f"OK: Revoked mapping (id={row['id']}, reason={reason!r})")
    finally:
        await conn.close()


async def cmd_set_default(args: Namespace) -> None:
    """Atomically set the active default company for a tenant."""
    operator_id = _validate_uuid(args.operator_id, "operator-id")
    organization_id = _validate_uuid(args.organization_id, "organization-id")
    company_id = _validate_uuid(args.company_id, "company-id")

    conn = await _connect()
    try:
        async with conn.transaction():
            # Authorization precedes every mutation (Fix 4).
            await _assert_operator_authorized(conn, operator_id)

            # Fix 1: lock the whole active mapping set of the tenant, ordered by
            # id, so concurrent default switches on different companies of the
            # same organisation serialise on the same rows in the same order.
            locked = await _lock_org_active_mappings(conn, organization_id)
            row = next(
                (r for r in locked if str(r["company_id"]) == str(company_id)),
                None,
            )
            if row is None:
                print(f"ERROR: No active mapping found for organization {organization_id} → company {company_id}", file=sys.stderr)
                raise SystemExit(1)

            if row["is_default"]:
                print(f"INFO: Company {company_id} is already the active default for organization {organization_id}")
                return

            # Atomically unset all other defaults for this org, then set this one
            await _unset_other_defaults(conn, organization_id, None)
            await conn.execute(
                """
                UPDATE compliance.company_organization_mapping
                SET is_default = true, updated_at = $1
                WHERE id = $2
                """,
                _now(),
                row["id"],
            )
            print(f"OK: Set default company {company_id} for organization {organization_id} (mapping id={row['id']})")
    finally:
        await conn.close()


async def cmd_list(args: Namespace) -> None:
    """List mappings."""
    conn = await _connect()
    try:
        if args.organization_id:
            org_id = _validate_uuid(args.organization_id, "organization-id")
            rows = await conn.fetch(
                """
                SELECT id, organization_id, company_id, is_default, status,
                       created_at, updated_at, created_by, revoked_at, revoked_by, revocation_reason
                FROM compliance.company_organization_mapping
                WHERE organization_id = $1
                ORDER BY created_at DESC
                """,
                org_id,
            )
        else:
            rows = await conn.fetch(
                """
                SELECT id, organization_id, company_id, is_default, status,
                       created_at, updated_at, created_by, revoked_at, revoked_by, revocation_reason
                FROM compliance.company_organization_mapping
                ORDER BY created_at DESC
                LIMIT 100
                """,
            )

        if not rows:
            print("No mappings found.")
            return

        print(f"{'ID':<38} {'Org ID':<38} {'Company ID':<38} {'Default':<8} {'Status':<10} {'Revoked By':<15}")
        print("-" * 145)
        for r in rows:
            rid = str(r["id"])
            oid = str(r["organization_id"])
            cid = str(r["company_id"])
            default = "yes" if r["is_default"] else "no"
            status = r["status"]
            revoked_by = str(r["revoked_by"]) if r["revoked_by"] else "-"
            print(f"{rid:<38} {oid:<38} {cid:<38} {default:<8} {status:<10} {revoked_by:<15}")
    finally:
        await conn.close()


def _build_parser() -> ArgumentParser:
    parser = ArgumentParser(description="Platform Operator CLI for tenant→company mapping")
    sub = parser.add_subparsers(dest="command", required=True)

    # map
    p_map = sub.add_parser("map", help="Create a tenant→company mapping")
    p_map.add_argument("--operator-id", required=True, help="Platform Operator UUID")
    p_map.add_argument("--organization-id", required=True, help="Tenant organization UUID")
    p_map.add_argument("--company-id", required=True, help="Accounting company UUID")
    p_map.add_argument("--default", action="store_true", help="Set as active default company")
    p_map.set_defaults(func=cmd_map)

    # revoke
    p_revoke = sub.add_parser("revoke", help="Revoke a tenant→company mapping")
    p_revoke.add_argument("--operator-id", required=True, help="Platform Operator UUID")
    p_revoke.add_argument("--organization-id", required=True, help="Tenant organization UUID")
    p_revoke.add_argument("--company-id", required=True, help="Accounting company UUID")
    p_revoke.add_argument("--reason", required=True, help="Revocation reason")
    p_revoke.set_defaults(func=cmd_revoke)

    # set-default
    p_default = sub.add_parser("set-default", help="Set active default company for a tenant")
    p_default.add_argument("--operator-id", required=True, help="Platform Operator UUID")
    p_default.add_argument("--organization-id", required=True, help="Tenant organization UUID")
    p_default.add_argument("--company-id", required=True, help="Accounting company UUID")
    p_default.set_defaults(func=cmd_set_default)

    # list
    p_list = sub.add_parser("list", help="List tenant→company mappings")
    p_list.add_argument("--organization-id", help="Filter by organization UUID")
    p_list.set_defaults(func=cmd_list)

    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()
    asyncio.run(args.func(args))


if __name__ == "__main__":
    main()
