"""CO-1 / CO-2 — the login path mints ``tid`` from resolved membership, and the
server cross-checks any signed ``tid`` against that membership's tenant.

Deployed path only: ``backend.main:app`` -> ``backend.api.router`` ->
``backend/api/routes/auth.py`` login, then ``backend/api/clients.py``.

CO-1 contract: a JWT issued by login carries ``tid`` = tenant of the active
organization membership (``app.organizations.tenant_id``), never a value taken
from the request body.

CO-2 contract: a request whose ``tid`` claim does not name the tenant of the
caller's selected membership answers 403 ``TENANT_MEMBERSHIP_MISMATCH`` and
reads no client rows.
"""

from __future__ import annotations

import hashlib
import os
import uuid

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from backend.main import app

_LOGIN_PASSWORD = "co1-login-passw0rd"
_LOGIN_EMAIL_TEMPLATE = "co1_login_{suffix}@example.com"


def _make_jwt(tenant_id: uuid.UUID, user_id: uuid.UUID) -> str:
    """Issue a JWT the deployed path accepts (same shape as the f2 fixture)."""
    import time

    import jwt

    from backend.config import settings

    payload = {
        "tid": str(tenant_id),
        "sub": str(user_id),
        "actor_type": "USER",
        "scopes": ["*"],
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


async def _login_role_is_privileged() -> bool:
    """True when the login connection's role can see ``app.organizations``.

    ``app.organizations`` has FORCE ROW LEVEL SECURITY and its policy reads
    ``app.require_tenant_id()``. Login has no tenant GUC yet — that is exactly
    what it is resolving — so a NOBYPASSRLS role sees no organization row and
    mints no ``tid``. Measured per run instead of assumed.
    """
    from backend.api.routes import auth as auth_module

    conn = await asyncpg.connect(auth_module.DSN)
    try:
        row = await conn.fetchrow(
            "SELECT rolsuper OR rolbypassrls AS privileged FROM pg_roles WHERE rolname = current_user"
        )
    finally:
        await conn.close()
    return bool(row and row["privileged"])


async def _seed_login_identity(
    session, *, role_code: str = "admin", membership_status: str = "active"
) -> dict:
    """Create tenant + user + credentials + organization + membership."""
    tid = uuid.uuid4()
    uid = uuid.uuid4()
    oid = uuid.uuid4()
    email = _LOGIN_EMAIL_TEMPLATE.format(suffix=tid.hex[:10])

    async with session.begin():
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
            {"t": str(tid), "u": str(uid)},
        )
        await session.execute(
            text(
                "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                "VALUES (:t, 'CO-1 Login Tenant', 'AGENCY', 'ACTIVE')"
            ),
            {"t": str(tid)},
        )
        await session.execute(
            text(
                "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
                "VALUES (:u, :e, 'Login', 'User', true, true)"
            ),
            {"u": str(uid), "e": email},
        )
        await session.execute(
            text(
                "INSERT INTO public.user_credentials (user_id, password_hash, password_salt) "
                "VALUES (:u, :h, 'salt')"
            ),
            {"u": str(uid), "h": hashlib.sha256(_LOGIN_PASSWORD.encode()).hexdigest()},
        )
        await session.execute(
            text(
                "INSERT INTO app.organizations (organization_id, tenant_id, name, legal_name, "
                "inn, legal_form, legal_address) "
                "VALUES (:o, :t, 'CO-1 Org', 'CO-1 Org LLC', :inn, 'LLC', '{}'::jsonb)"
            ),
            {"o": str(oid), "t": str(tid), "inn": f"79{tid.int % 10**10:010d}"},
        )
        await session.execute(
            text(
                "INSERT INTO public.organization_members (id, organization_id, user_id, role_code, status) "
                "VALUES (:mid, :o, :u, :r, :s)"
            ),
            {
                "mid": str(uuid.uuid4()),
                "o": str(oid),
                "u": str(uid),
                "r": role_code,
                "s": membership_status,
            },
        )
    return {"tenant_id": tid, "organization_id": oid, "user_id": uid, "email": email}


@pytest.mark.asyncio
async def test_login_mints_tid_from_active_membership(f2_admin_session):
    """Login answers a token whose ``tid`` is the membership's organization tenant."""
    identity = await _seed_login_identity(f2_admin_session)
    privileged = await _login_role_is_privileged()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/auth/login",
            json={"email": identity["email"], "password": _LOGIN_PASSWORD},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        token = body["token"]

        import jwt as pyjwt

        from backend.config import settings

        claims = pyjwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        assert claims["sub"] == str(identity["user_id"])
        assert claims["role"] == "admin"
        # P0-C3 / W-3: a stolen token is usable for 60 minutes, not 24 hours.
        assert claims["exp"] - claims["iat"] == settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
        assert settings.ACCESS_TOKEN_EXPIRE_MINUTES == 60

        if not privileged:
            # The login role itself cannot see app.organizations before a tenant
            # GUC exists. The tid is resolved by the SECURITY DEFINER
            # app.login_membership() instead, so it is still minted.
            from backend.api.routes import auth as auth_module

            probe = await asyncpg.connect(auth_module.DSN)
            try:
                visible = await probe.fetchval("SELECT count(*) FROM app.organizations")
            finally:
                await probe.close()
            assert visible == 0, (
                "premise broken: the login role now sees app.organizations directly"
            )

        assert claims.get("tid") == str(identity["tenant_id"]), (
            "login must mint tid from app.organizations.tenant_id of the membership"
        )
        clients = await client.get(
            "/api/v1/clients", headers={"Authorization": f"Bearer {token}"}
        )
        assert clients.status_code == 200, clients.text
        properties = await client.get(
            "/api/v1/properties", headers={"Authorization": f"Bearer {token}"}
        )
        assert properties.status_code == 200, properties.text


@pytest.mark.asyncio
async def test_tid_claim_must_match_selected_membership_tenant(f2_admin_session, f2_tenant):
    """A signed tid naming another tenant is refused even on a privileged role."""
    other = await _seed_login_identity(f2_admin_session, role_code="agent")

    # Caller = user of tenant A, but the claim names tenant B.
    forged = _make_jwt(other["tenant_id"], f2_tenant["user_id"])
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/clients", headers={"Authorization": f"Bearer {forged}"}
        )
        assert resp.status_code == 403, resp.text
        assert resp.json()["detail"] == "TENANT_MEMBERSHIP_MISMATCH"

        forged_properties = await client.get(
            "/api/v1/properties", headers={"Authorization": f"Bearer {forged}"}
        )
        assert forged_properties.status_code == 403, forged_properties.text
        assert forged_properties.json()["detail"] == "TENANT_MEMBERSHIP_MISMATCH"

        honest = _make_jwt(f2_tenant["tenant_id"], f2_tenant["user_id"])
        ok = await client.get(
            "/api/v1/clients", headers={"Authorization": f"Bearer {honest}"}
        )
        assert ok.status_code == 200, ok.text
        honest_properties = await client.get(
            "/api/v1/properties", headers={"Authorization": f"Bearer {honest}"}
        )
        assert honest_properties.status_code == 200, honest_properties.text


@pytest.mark.asyncio
async def test_login_on_nobypassrls_connection_mints_tid_from_membership(
    f2_admin_session, monkeypatch
):
    """P45-IR-09 — the real login path on a NOBYPASSRLS connection.

    Approved model (P0B): ``app.login_membership(uuid)`` is SECURITY DEFINER
    with a pinned ``search_path`` and takes only a user id, so it resolves the
    membership under its owner's rights regardless of the caller's RLS flags.
    The security invariant is therefore that the runtime connection cannot read
    other tenants' rows *and* that login mints ``tid`` only from a confirmed
    active membership — not that login must fail for lacking BYPASSRLS.
    """
    from backend.api.routes import auth as auth_module
    from backend.config import settings

    rls_dsn = os.environ.get("REALTOROS_RLS_DSN")
    if not rls_dsn:
        pytest.skip("REALTOROS_RLS_DSN is not set; RLS login role not available")

    identity = await _seed_login_identity(f2_admin_session)

    conn = await asyncpg.connect(rls_dsn)
    try:
        flags = await conn.fetchrow(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        )
    finally:
        await conn.close()
    assert not flags["rolsuper"] and not flags["rolbypassrls"], (
        "this test only proves something on a NOBYPASSRLS role"
    )

    async def _rls_connection():
        return await asyncpg.connect(rls_dsn)

    monkeypatch.setattr(auth_module, "_acquire_connection", _rls_connection)
    monkeypatch.setattr(auth_module, "_release_connection", _release)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/auth/login",
            json={"email": identity["email"], "password": _LOGIN_PASSWORD},
        )
        assert resp.status_code == 200, resp.text
        token = resp.json()["token"]

        import jwt as pyjwt

        claims = pyjwt.decode(
            token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
        assert claims["sub"] == str(identity["user_id"])
        assert claims.get("tid") == str(identity["tenant_id"]), (
            "tid must come from the confirmed membership's organization"
        )
        assert claims["role"] == "admin"

        # The invariant behind the definer function: holding this token does not
        # let the runtime role read another tenant's rows directly.
        other = await _seed_login_identity(f2_admin_session)
        direct = await asyncpg.connect(rls_dsn)
        try:
            await direct.execute(
                "SELECT set_config('app.tenant_id', $1, false)",
                str(identity["tenant_id"]),
            )
            leaked = await direct.fetchval(
                "SELECT count(*) FROM app.organizations WHERE tenant_id = $1",
                other["tenant_id"],
            )
        finally:
            await direct.close()
        assert leaked == 0, "tenant-scoped connection must not see a foreign organization"


@pytest.mark.asyncio
async def test_login_membership_definer_contract(f2_admin_session):
    """``app.login_membership`` is the only pre-auth membership read, and it is
    a narrow definer: one uuid parameter, pinned ``search_path``, no EXECUTE for
    PUBLIC, and it returns only rows of an active membership for that user.
    """
    flags = (
        await f2_admin_session.execute(
            text("SELECT prosecdef, provolatile, proconfig FROM pg_proc p "
                 "JOIN pg_namespace n ON n.oid = p.pronamespace "
                 "WHERE n.nspname = 'app' AND p.proname = 'login_membership'")
        )
    ).one()
    prosecdef, provolatile, proconfig = flags
    # asyncpg returns the "char" catalog column as bytes.
    if isinstance(provolatile, bytes):
        provolatile = provolatile.decode()
    assert prosecdef is True, "pre-auth membership read must be SECURITY DEFINER"
    assert provolatile == "s", "membership lookup must be STABLE"
    assert proconfig and any(
        cfg.lower().startswith("search_path=") for cfg in proconfig
    ), "a definer function needs a pinned search_path"

    args = (
        await f2_admin_session.execute(
            text(
                "SELECT array_agg(format_type(t, NULL)) FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace, "
                "unnest(p.proargtypes) AS t "
                "WHERE n.nspname = 'app' AND p.proname = 'login_membership'"
            )
        )
    ).scalar_one()
    assert args == ["uuid"], f"no tenant parameter may be injectable: {args}"

    public_exec = (
        await f2_admin_session.execute(
            text(
                "SELECT count(*) FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid = p.pronamespace, "
                "aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
                "WHERE n.nspname = 'app' AND p.proname = 'login_membership' "
                "AND a.grantee = 0 AND a.privilege_type = 'EXECUTE'"
            )
        )
    ).scalar_one()
    assert public_exec == 0, "EXECUTE must not be granted to PUBLIC"

    # Behaviour: a user whose membership is not active gets no row, so login
    # mints no tid for them.
    # The read-only contract queries above autobegin a transaction; the seed
    # opens its own, so the implicit one has to be released first.
    await f2_admin_session.rollback()
    identity = await _seed_login_identity(f2_admin_session, membership_status="suspended")
    rows = (
        await f2_admin_session.execute(
            text("SELECT tenant_id FROM app.login_membership(:u)"),
            {"u": identity["user_id"]},
        )
    ).all()
    assert rows == [], "an inactive membership must not resolve to a tenant"

    # A user id with no membership at all resolves to nothing either.
    rows = (
        await f2_admin_session.execute(
            text("SELECT tenant_id FROM app.login_membership(:u)"),
            {"u": uuid.uuid4()},
        )
    ).all()
    assert rows == []


async def _release(conn) -> None:
    await conn.close()
