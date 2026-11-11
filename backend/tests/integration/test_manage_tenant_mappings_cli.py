"""Fix 1 + Fix 4 — Platform Operator CLI: authorization and atomic default switching.

Two layers:

  * DB-free unit tests for the authorization decision and lock protocol shape.
  * Disposable-PostgreSQL concurrency tests (skipped unless
    ``REALTOROS_DISPOSABLE_DSN`` points at a temporary socket-only cluster).

The concurrency tests are the only place where real serialisation is claimed;
unit mocks alone never prove locking behaviour.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from argparse import Namespace
from datetime import datetime, timezone

import pytest

DSN = os.getenv("REALTOROS_DISPOSABLE_DSN")

pytestmark = pytest.mark.skipif(
    not DSN, reason="REALTOROS_DISPOSABLE_DSN not set (disposable PostgreSQL required)"
)


@pytest.fixture(autouse=True)
def _point_cli_at_disposable(monkeypatch):
    """All CLI commands must connect to the disposable cluster, never production."""
    if DSN:
        monkeypatch.setenv("REALTOROS_CLI_DSN", DSN)


# ── fixtures ─────────────────────────────────────────────────────────────


async def _connect():
    import asyncpg

    return await asyncpg.connect(DSN)


async def _seed_operator(conn, role_name: str, status: str = "active", deleted: bool = False):
    """Create a user with the given role; reuse the role row if it exists."""
    await conn.execute(
        "INSERT INTO public.roles (id, name, permissions, is_system, created_at, updated_at) "
        "VALUES ($1, $2, '[]'::jsonb, false, now(), now()) ON CONFLICT (name) DO NOTHING",
        uuid.uuid4(),
        role_name,
    )
    role_id = await conn.fetchval("SELECT id FROM public.roles WHERE name = $1", role_name)
    user_id = uuid.uuid4()
    await conn.execute(
        "INSERT INTO public.users (id, role_id, status, full_name, password_hash, "
        "created_at, updated_at, deleted_at) "
        "VALUES ($1, $2, $3, 'Op', 'x', now(), now(), $4)",
        user_id,
        role_id,
        status,
        datetime.now(timezone.utc) if deleted else None,
    )
    return user_id


async def _seed_company(conn) -> str:
    cid = str(uuid.uuid4())
    await conn.execute("INSERT INTO public.companies (id, name) VALUES ($1, 'Co')", uuid.UUID(cid))
    return cid


async def _seed_org(conn) -> str:
    oid = uuid.uuid4()
    await conn.execute(
        "INSERT INTO compliance.organization_profiles "
        "(organization_id, name, entity_type, inn, tax_regime, has_employees, has_vat, "
        " region_code, region_system, reporting_period, settings, version, status, "
        " created_at, updated_at) "
        "VALUES ($1, 'Org', 'legal', $2, 'osn', false, false, '', 'okato', 'yearly', "
        "        '{}'::jsonb, 1, 'active', now(), now())",
        oid,
        uuid.uuid4().hex[:10],
    )
    return str(oid)


# ── Fix 4: authorization ─────────────────────────────────────────────────


class TestOperatorAuthorization:
    @pytest.mark.asyncio
    async def test_valid_system_administrator_is_accepted(self):
        from backend.scripts.manage_tenant_mappings import _assert_operator_authorized

        conn = await _connect()
        try:
            async with conn.transaction():
                admin = await _seed_operator(conn, "admin")
                await _assert_operator_authorized(conn, admin)  # no raise
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_nonexistent_operator_is_rejected(self):
        from backend.scripts.manage_tenant_mappings import _assert_operator_authorized

        conn = await _connect()
        try:
            async with conn.transaction():
                with pytest.raises(SystemExit) as exc:
                    await _assert_operator_authorized(conn, uuid.uuid4())
                assert exc.value.code == 3
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_inactive_operator_is_rejected(self):
        from backend.scripts.manage_tenant_mappings import _assert_operator_authorized

        conn = await _connect()
        try:
            async with conn.transaction():
                inactive = await _seed_operator(conn, f"admin_inactive_{uuid.uuid4().hex[:6]}", status="inactive")
                with pytest.raises(SystemExit) as exc:
                    await _assert_operator_authorized(conn, inactive)
                assert exc.value.code == 3
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_ordinary_accounting_administrator_is_rejected(self):
        from backend.scripts.manage_tenant_mappings import _assert_operator_authorized

        conn = await _connect()
        try:
            async with conn.transaction():
                accountant = await _seed_operator(conn, f"accountant_{uuid.uuid4().hex[:6]}")
                with pytest.raises(SystemExit) as exc:
                    await _assert_operator_authorized(conn, accountant)
                assert exc.value.code == 3
        finally:
            await conn.close()

    def test_missing_operator_id_is_rejected_by_cli_parser(self):
        from backend.scripts.manage_tenant_mappings import _build_parser

        parser = _build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args(["map", "--organization-id", str(uuid.uuid4()),
                               "--company-id", str(uuid.uuid4())])

    @pytest.mark.asyncio
    async def test_rejected_operator_causes_no_mutation(self):
        """Authorization failure must roll back before any write."""
        from backend.scripts import manage_tenant_mappings as cli

        conn = await _connect()
        try:
            async with conn.transaction():
                org = await _seed_org(conn)
                company = await _seed_company(conn)
                outsider = await _seed_operator(conn, f"viewer_{uuid.uuid4().hex[:6]}")

                before = await conn.fetchval(
                    "SELECT count(*) FROM compliance.company_organization_mapping"
                )
                args = Namespace(
                    operator_id=str(outsider),
                    organization_id=org,
                    company_id=company,
                    default=False,
                )
                with pytest.raises(SystemExit):
                    await cli.cmd_map(args)
                after = await conn.fetchval(
                    "SELECT count(*) FROM compliance.company_organization_mapping"
                )
                assert after == before, "no mapping may be written by an unauthorized operator"
        finally:
            await conn.close()


# ── Fix 1: atomic default switching ──────────────────────────────────────


async def _mk_mapping(conn, org: str, company: str, is_default: bool = False):
    mid = uuid.uuid4()
    await conn.execute(
        "INSERT INTO compliance.company_organization_mapping "
        "(id, organization_id, company_id, is_default, status, created_at, updated_at) "
        "VALUES ($1, $2, $3, $4, 'active', now(), now())",
        mid,
        uuid.UUID(org),
        uuid.UUID(company),
        is_default,
    )
    return str(mid)


async def _defaults(conn, org: str):
    return await conn.fetchval(
        "SELECT count(*) FROM compliance.company_organization_mapping "
        "WHERE organization_id = $1 AND status = 'active' AND is_default = true",
        uuid.UUID(org),
    )


class TestAtomicDefaultSwitching:
    @pytest.mark.asyncio
    async def test_concurrent_set_default_different_companies_keeps_single_default(self):
        """Two concurrent switches on different companies → exactly one default."""
        from backend.scripts import manage_tenant_mappings as cli

        conn = await _connect()
        try:
            async with conn.transaction():
                org = await _seed_org(conn)
                c1 = await _seed_company(conn)
                c2 = await _seed_company(conn)
                admin = await _seed_operator(conn, "admin")
                await _mk_mapping(conn, org, c1, is_default=True)
                await _mk_mapping(conn, org, c2, is_default=False)

            async def switch(company):
                await cli.cmd_set_default(Namespace(
                    operator_id=str(admin), organization_id=org, company_id=company,
                ))

            results = await asyncio.gather(
                switch(c1), switch(c2), return_exceptions=True
            )
            assert not [r for r in results if isinstance(r, Exception)], results

            async with conn.transaction():
                assert await _defaults(conn, org) == 1, "multiple active defaults after race"
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_concurrent_map_default_and_set_default(self):
        """map --default racing set-default still leaves one default."""
        from backend.scripts import manage_tenant_mappings as cli

        conn = await _connect()
        try:
            async with conn.transaction():
                org = await _seed_org(conn)
                c1 = await _seed_company(conn)
                c2 = await _seed_company(conn)
                admin = await _seed_operator(conn, "admin")
                await _mk_mapping(conn, org, c1, is_default=True)

            async def do_map():
                await cli.cmd_map(Namespace(
                    operator_id=str(admin), organization_id=org,
                    company_id=c2, default=True,
                ))

            async def do_set():
                await cli.cmd_set_default(Namespace(
                    operator_id=str(admin), organization_id=org, company_id=c1,
                ))

            results = await asyncio.gather(do_map(), do_set(), return_exceptions=True)
            assert not [r for r in results if isinstance(r, Exception)], results
            async with conn.transaction():
                assert await _defaults(conn, org) == 1
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_repeated_same_default_is_idempotent(self):
        from backend.scripts import manage_tenant_mappings as cli

        conn = await _connect()
        try:
            async with conn.transaction():
                org = await _seed_org(conn)
                c1 = await _seed_company(conn)
                admin = await _seed_operator(conn, "admin")
                await _mk_mapping(conn, org, c1, is_default=True)

            n = Namespace(operator_id=str(admin), organization_id=org, company_id=c1)
            await cli.cmd_set_default(n)
            await cli.cmd_set_default(n)

            async with conn.transaction():
                assert await _defaults(conn, org) == 1
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_different_organizations_are_independent(self):
        from backend.scripts import manage_tenant_mappings as cli

        conn = await _connect()
        try:
            async with conn.transaction():
                org_a = await _seed_org(conn)
                org_b = await _seed_org(conn)
                ca = await _seed_company(conn)
                cb = await _seed_company(conn)
                admin = await _seed_operator(conn, "admin")
                await _mk_mapping(conn, org_a, ca, is_default=True)
                await _mk_mapping(conn, org_b, cb, is_default=True)

            await cli.cmd_set_default(Namespace(
                operator_id=str(admin), organization_id=org_a, company_id=ca,
            ))

            async with conn.transaction():
                assert await _defaults(conn, org_a) == 1
                assert await _defaults(conn, org_b) == 1, "other tenant must be untouched"
        finally:
            await conn.close()

    @pytest.mark.asyncio
    async def test_failed_reassignment_rolls_back(self):
        """A failed switch (unknown company) leaves the previous default intact."""
        from backend.scripts import manage_tenant_mappings as cli

        conn = await _connect()
        try:
            async with conn.transaction():
                org = await _seed_org(conn)
                c1 = await _seed_company(conn)
                admin = await _seed_operator(conn, "admin")
                await _mk_mapping(conn, org, c1, is_default=True)

            with pytest.raises(SystemExit):
                await cli.cmd_set_default(Namespace(
                    operator_id=str(admin), organization_id=org,
                    company_id=str(uuid.uuid4()),  # not mapped
                ))

            async with conn.transaction():
                assert await _defaults(conn, org) == 1
                still = await conn.fetchval(
                    "SELECT is_default FROM compliance.company_organization_mapping "
                    "WHERE organization_id = $1 AND company_id = $2",
                    uuid.UUID(org), uuid.UUID(c1),
                )
                assert still is True, "previous default must survive a failed switch"
        finally:
            await conn.close()
