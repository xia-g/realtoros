"""P0-b — pre-auth tenant access.

Companion of ``docs/architecture/target-database/P0B_PREAUTH_TENANT_ACCESS.sql`` and
``P0B_PREAUTH_TENANT_ACCESS.md``. Every test here asserts the *secure* state, so it fails on
the current database (no RLS on the two tables, full DML for the runtime role) and passes
once the DDL is applied. The ``xfail(strict=True)`` markers encode that: applying the DDL
makes them XPASS and therefore red until the markers are removed, which is the intended
hand-off step.

Seeding goes through ``privileged_session_factory`` on purpose: after the DDL the runtime
role cannot insert (or delete) a tenant.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.config import settings

pytestmark = pytest.mark.rls

RUNTIME_ROLE = settings.DB_RUNTIME_USER
DEFINER_ROLE = f"{RUNTIME_ROLE}_tenant_status_definer"


@pytest.fixture
async def tenants(privileged_session_factory: async_sessionmaker[AsyncSession]):
    """Two ACTIVE tenants and one SUSPENDED, created and removed with a privileged session."""
    ids = {"a": uuid4(), "b": uuid4(), "suspended": uuid4()}
    values = [str(i) for i in ids.values()]

    async with privileged_session_factory() as session:
        await session.execute(
            text(
                """
                INSERT INTO public.tenants (tenant_id, name, tenant_type, status)
                VALUES (:a, 'P0B Alpha', 'AGENCY', 'ACTIVE'),
                       (:b, 'P0B Beta', 'AGENCY', 'ACTIVE'),
                       (:s, 'P0B Suspended', 'AGENCY', 'SUSPENDED')
                ON CONFLICT (tenant_id) DO NOTHING
                """
            ),
            {"a": values[0], "b": values[1], "s": values[2]},
        )
        await session.commit()

    try:
        yield ids
    finally:
        async with privileged_session_factory() as session:
            await session.execute(
                text("DELETE FROM public.tenant_configurations WHERE tenant_id = ANY(:ids)"),
                {"ids": values},
            )
            await session.execute(
                text("DELETE FROM public.tenants WHERE tenant_id = ANY(:ids)"),
                {"ids": values},
            )
            await session.commit()


async def _bind(session: AsyncSession, tenant_id, user_id) -> None:
    await session.execute(
        text("SELECT app.bind_session(:t, :u, 'SERVICE', 'test')"),
        {"t": str(tenant_id), "u": str(user_id)},
    )


@pytest.mark.asyncio
async def test_runtime_reads_only_its_own_tenant_row(
    session_factory: async_sessionmaker[AsyncSession], tenants
):
    async with session_factory() as session:
        await _bind(session, tenants["a"], uuid4())

        total = (await session.execute(text("SELECT count(*) FROM public.tenants"))).scalar_one()
        assert total == 1, f"runtime saw {total} tenant rows with tenant A bound"

        other = (
            await session.execute(
                text("SELECT count(*) FROM public.tenants WHERE tenant_id = :b"),
                {"b": str(tenants["b"])},
            )
        ).scalar_one()
        assert other == 0


@pytest.mark.asyncio
async def test_runtime_sees_no_tenants_without_context(
    session_factory: async_sessionmaker[AsyncSession], tenants
):
    async with session_factory() as session:
        total = (await session.execute(text("SELECT count(*) FROM public.tenants"))).scalar_one()
        assert total == 0


@pytest.mark.asyncio
async def test_tenant_configurations_hidden_without_context(
    session_factory: async_sessionmaker[AsyncSession], tenants
):
    async with session_factory() as session:
        total = (
            await session.execute(text("SELECT count(*) FROM public.tenant_configurations"))
        ).scalar_one()
        assert total == 0


@pytest.mark.asyncio
async def test_tenant_configurations_cross_tenant_read_and_write(
    session_factory: async_sessionmaker[AsyncSession], tenants
):
    async with session_factory() as session:
        await _bind(session, tenants["a"], uuid4())

        rows = (
            await session.execute(
                text("SELECT count(*) FROM public.tenant_configurations WHERE tenant_id = :b"),
                {"b": str(tenants["b"])},
            )
        ).scalar_one()
        assert rows == 0

        updated = await session.execute(
            text(
                "UPDATE public.tenant_configurations SET settings = '{}'::jsonb "
                "WHERE tenant_id = :b"
            ),
            {"b": str(tenants["b"])},
        )
        assert updated.rowcount == 0

        with pytest.raises(Exception) as excinfo:
            await session.execute(
                text(
                    "INSERT INTO public.tenant_configurations (tenant_id, subscription_tier) "
                    "VALUES (:b, 'free')"
                ),
                {"b": str(tenants["b"])},
            )
        assert "42501" in str(excinfo.value) or "row-level security" in str(excinfo.value)


@pytest.mark.asyncio
async def test_runtime_cannot_write_the_tenant_root(
    session_factory: async_sessionmaker[AsyncSession], tenants
):
    for statement in (
        "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
        "VALUES (:new, 'P0B Intruder', 'AGENCY', 'ACTIVE')",
        "UPDATE public.tenants SET status = 'SUSPENDED' WHERE tenant_id = :b",
        "DELETE FROM public.tenants WHERE tenant_id = :b",
    ):
        # One transaction per statement: the first 42501 aborts the transaction,
        # and every later statement would only report "transaction is aborted".
        async with session_factory() as session:
            await _bind(session, tenants["a"], uuid4())
            with pytest.raises(Exception) as excinfo:
                await session.execute(
                    text(statement), {"b": str(tenants["b"]), "new": str(uuid4())}
                )
            assert "42501" in str(excinfo.value) or "permission denied" in str(excinfo.value)


@pytest.mark.asyncio
async def test_login_tenant_status_returns_status_and_null(
    session_factory: async_sessionmaker[AsyncSession], tenants
):
    async with session_factory() as session:
        status = (
            await session.execute(
                text("SELECT app.login_tenant_status(:t)"), {"t": str(tenants["suspended"])}
            )
        ).scalar_one()
        assert status == "SUSPENDED"

        missing = (
            await session.execute(
                text("SELECT app.login_tenant_status(:t)"), {"t": str(uuid4())}
            )
        ).scalar_one()
        assert missing is None


@pytest.mark.asyncio
async def test_login_tenant_status_has_no_public_execute(
    session_factory: async_sessionmaker[AsyncSession],
):
    async with session_factory() as session:
        row = (
            await session.execute(
                text(
                    """
                    SELECT has_function_privilege('public', p.oid, 'EXECUTE') AS public_exec,
                           p.prosecdef,
                           p.proconfig,
                           pg_get_userbyid(p.proowner) AS owner
                      FROM pg_proc p
                     WHERE p.oid = 'app.login_tenant_status(uuid)'::regprocedure
                    """
                )
            )
        ).one()
        assert row.public_exec is False
        assert row.prosecdef is True
        assert row.proconfig == ["search_path=pg_catalog, pg_temp"]
        assert row.owner == DEFINER_ROLE

        runtime_exec = (
            await session.execute(
                text(
                    "SELECT has_function_privilege(:r, "
                    "'app.login_tenant_status(uuid)'::regprocedure, 'EXECUTE')"
                ),
                {"r": RUNTIME_ROLE},
            )
        ).scalar_one()
        assert runtime_exec is True


@pytest.mark.asyncio
async def test_definer_role_is_narrow(
    session_factory: async_sessionmaker[AsyncSession],
):
    async with session_factory() as session:
        role = (
            await session.execute(
                text(
                    "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, "
                    "rolbypassrls, rolinherit FROM pg_roles WHERE rolname = :r"
                ),
                {"r": DEFINER_ROLE},
            )
        ).one_or_none()
        assert role is not None, f"{DEFINER_ROLE} does not exist"
        assert role.rolbypassrls is True
        assert role.rolcanlogin is False
        assert role.rolinherit is False
        assert role.rolsuper is False
        assert role.rolcreatedb is False
        assert role.rolcreaterole is False

        member = (
            await session.execute(
                text("SELECT pg_has_role(:runtime, :definer, 'MEMBER')"),
                {"runtime": RUNTIME_ROLE, "definer": DEFINER_ROLE},
            )
        ).scalar_one()
        assert member is False

        # information_schema.role_table_grants hides grants of roles the current
        # user is not a member of, so the definer's ACL is read from pg_class.
        grants = (
            await session.execute(
                text(
                    """
                    SELECT n.nspname AS table_schema,
                           c.relname AS table_name,
                           a.privilege_type
                      FROM pg_class c
                      JOIN pg_namespace n ON n.oid = c.relnamespace
                      CROSS JOIN LATERAL aclexplode(c.relacl) a
                     WHERE a.grantee = (SELECT oid FROM pg_roles WHERE rolname = :r)
                       AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
                    """
                ),
                {"r": DEFINER_ROLE},
            )
        ).all()
        assert [(g.table_schema, g.table_name, g.privilege_type) for g in grants] == [
            ("public", "tenants", "SELECT")
        ]


@pytest.mark.asyncio
async def test_no_security_definer_function_is_owned_by_runtime(
    session_factory: async_sessionmaker[AsyncSession],
):
    async with session_factory() as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT n.nspname || '.' || p.proname AS fn,
                           pg_get_userbyid(p.proowner) AS owner
                      FROM pg_proc p
                      JOIN pg_namespace n ON n.oid = p.pronamespace
                     WHERE n.nspname IN ('app', 'public') AND p.prosecdef
                    """
                )
            )
        ).all()
        offenders = [r.fn for r in rows if r.owner == RUNTIME_ROLE]
        assert offenders == [], f"runtime owns SECURITY DEFINER functions: {offenders}"


@pytest.mark.asyncio
async def test_runtime_keeps_config_write_for_its_own_tenant(
    session_factory: async_sessionmaker[AsyncSession], tenants
):
    """The settings store merges with INSERT ... ON CONFLICT DO UPDATE (store.py:231)."""
    async with session_factory() as session:
        await _bind(session, tenants["a"], uuid4())
        await session.execute(
            text(
                """
                INSERT INTO public.tenant_configurations (tenant_id, settings)
                VALUES (:a, '{"p0b": true}'::jsonb)
                ON CONFLICT (tenant_id) DO UPDATE
                   SET settings = public.tenant_configurations.settings || EXCLUDED.settings
                """
            ),
            {"a": str(tenants["a"])},
        )
        stored = (
            await session.execute(
                text("SELECT settings FROM public.tenant_configurations WHERE tenant_id = :a"),
                {"a": str(tenants["a"])},
            )
        ).scalar_one()
        assert stored["p0b"] is True
