"""P0-C1 — a tenant's status is re-read on every authenticated request.

Security invariant under test: once ``public.tenants.status`` stops being
``ACTIVE``, access is refused immediately, without waiting for the JWT to
expire. The checks fail closed (unknown or unreadable status never passes), and
re-activation restores access without a new token.

Seeding goes through ``DATABASE_ADMIN_URL`` (``f2_admin_session``) because the
runtime role holds SELECT alone on ``public.tenants`` (P0B).
"""

from __future__ import annotations

import hashlib
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from backend.core import tenant_status
from backend.main import app

_LOGIN_PASSWORD = "p0c1-login-passw0rd"


async def _seed_identity(session) -> dict:
    """Tenant (ACTIVE) + user + credentials + organization + admin membership."""
    tid, uid, oid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    email = f"p0c1_{tid.hex[:10]}@example.com"
    async with session.begin():
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
            {"t": str(tid), "u": str(uid)},
        )
        await session.execute(
            text(
                "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                "VALUES (:t, 'P0-C1 Tenant', 'AGENCY', 'ACTIVE')"
            ),
            {"t": str(tid)},
        )
        await session.execute(
            text(
                "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
                "VALUES (:u, :e, 'P0C1', 'User', true, true)"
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
                "VALUES (:o, :t, 'P0-C1 Org', 'P0-C1 Org LLC', :inn, 'LLC', '{}'::jsonb)"
            ),
            {"o": str(oid), "t": str(tid), "inn": f"79{tid.int % 10**10:010d}"},
        )
        await session.execute(
            text(
                "INSERT INTO public.organization_members (id, organization_id, user_id, role_code, status) "
                "VALUES (:mid, :o, :u, 'admin', 'active')"
            ),
            {"mid": str(uuid.uuid4()), "o": str(oid), "u": str(uid)},
        )
    return {"tenant_id": tid, "organization_id": oid, "user_id": uid, "email": email}


async def _set_status(session, tenant_id: uuid.UUID, status: str) -> None:
    await session.execute(
        text("UPDATE public.tenants SET status = :s WHERE tenant_id = :t"),
        {"s": status, "t": str(tenant_id)},
    )
    await session.commit()


async def _login(client: AsyncClient, identity: dict, password: str = _LOGIN_PASSWORD):
    return await client.post(
        "/api/v1/auth/login",
        json={"email": identity["email"], "password": password},
    )


@pytest.mark.asyncio
async def test_suspended_tenant_loses_access_with_existing_token(f2_admin_session):
    """A JWT minted while ACTIVE must stop working the moment the tenant is suspended."""
    identity = await _seed_identity(f2_admin_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        login = await _login(client, identity)
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['token']}"}

        allowed = await client.get("/api/v1/clients", headers=headers)
        assert allowed.status_code == 200, allowed.text

        await _set_status(f2_admin_session, identity["tenant_id"], "SUSPENDED")

        blocked = await client.get("/api/v1/clients", headers=headers)
        assert blocked.status_code == 403, blocked.text
        assert blocked.json()["detail"] == {
            "code": "TENANT_INACTIVE",
            "message": "Tenant is not active",
        }

        # Re-activation restores access with the same, already-issued token.
        await _set_status(f2_admin_session, identity["tenant_id"], "ACTIVE")
        restored = await client.get("/api/v1/clients", headers=headers)
        assert restored.status_code == 200, restored.text


@pytest.mark.asyncio
@pytest.mark.parametrize("status_value", ["ONBOARDING", "ARCHIVED"])
async def test_non_active_statuses_are_refused(f2_admin_session, status_value):
    """Q-9: only ACTIVE carries access; ONBOARDING and ARCHIVED do not."""
    identity = await _seed_identity(f2_admin_session)
    await _set_status(f2_admin_session, identity["tenant_id"], status_value)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        login = await _login(client, identity)
        assert login.status_code == 403, login.text
        assert login.json()["detail"]["code"] == "TENANT_INACTIVE"


@pytest.mark.asyncio
async def test_status_read_failure_fails_closed(f2_admin_session, monkeypatch):
    """An unreadable status is 503, never a pass."""
    identity = await _seed_identity(f2_admin_session)

    async def _boom(*_args, **_kwargs):
        raise tenant_status.TenantStatusUnavailableError(identity["tenant_id"])

    monkeypatch.setattr("backend.api.dependencies.ensure_tenant_active", _boom)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        login = await _login(client, identity)
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['token']}"}
        resp = await client.get("/api/v1/clients", headers=headers)
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "TENANT_STATUS_UNAVAILABLE"


@pytest.mark.asyncio
async def test_login_refuses_suspended_tenant_after_valid_password(f2_admin_session):
    """Login answers 403 TENANT_INACTIVE only after the credential succeeds."""
    identity = await _seed_identity(f2_admin_session)
    await _set_status(f2_admin_session, identity["tenant_id"], "SUSPENDED")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await _login(client, identity)

    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"] == {
        "code": "TENANT_INACTIVE",
        "message": "Tenant is not active",
    }
    assert "token" not in resp.json()


@pytest.mark.asyncio
async def test_login_wrong_password_does_not_disclose_tenant_status(f2_admin_session):
    """W-1: a failed credential yields the generic 401, never the tenant status."""
    identity = await _seed_identity(f2_admin_session)
    await _set_status(f2_admin_session, identity["tenant_id"], "SUSPENDED")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await _login(client, identity, password="definitely-wrong")

    assert resp.status_code == 401, resp.text
    assert "TENANT" not in str(resp.json())


@pytest.mark.asyncio
async def test_mcp_dispatch_refuses_inactive_tenant(f2_admin_session):
    """The MCP JSON-RPC entry point enforces the same status before any tool runs."""
    identity = await _seed_identity(f2_admin_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        login = await _login(client, identity)
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['token']}"}

        await _set_status(f2_admin_session, identity["tenant_id"], "SUSPENDED")

        resp = await client.post(
            "/api/v1/mcp/",
            headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "TENANT_INACTIVE"


@pytest.mark.parametrize("status_value", ["SUSPENDED", "ARCHIVED", "ONBOARDING", None, "BOGUS", ""])
def test_only_active_passes_the_rule(status_value):
    """The rule is fail-closed for every value other than ACTIVE."""
    with pytest.raises(tenant_status.TenantInactiveError):
        tenant_status.assert_tenant_active(status_value, tenant_id=uuid.uuid4())


def test_active_passes_the_rule():
    tenant_status.assert_tenant_active("ACTIVE", tenant_id=uuid.uuid4())
