"""Acceptance for the production posting API (WO_POSTING_API_PRODUCTION).

The app under test is ``backend.main:app`` — the same ASGI object uvicorn
serves — so ``backend.api.router`` is exercised rather than the legacy
``backend.app`` package. Run it with ``DATABASE_URL`` pointing at the
NOBYPASSRLS runtime role: seeding goes through ``DATABASE_ADMIN_URL``, every
request goes through RLS.

Covered: create, replay, 409 on another payload, concurrent repeats, tenant
isolation (foreign deal, foreign read, no partial rows), RFC 7807 shape, RBAC.
"""
from __future__ import annotations

import asyncio
import time
from uuid import UUID, uuid4

import jwt
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from backend.config import settings
from backend.main import app

pytestmark = pytest.mark.asyncio


def _async_dsn(dsn: str) -> str:
    return dsn if dsn.startswith("postgresql+asyncpg://") else dsn.replace(
        "postgresql://", "postgresql+asyncpg://"
    )


@pytest_asyncio.fixture
async def admin_engine():
    dsn = settings.DATABASE_ADMIN_URL
    if not dsn:
        pytest.fail("DATABASE_ADMIN_URL is required to seed tenants (P0B)")
    engine = create_async_engine(
        _async_dsn(dsn),
        poolclass=AsyncAdaptedQueuePool,
        pool_size=3,
        max_overflow=2,
        pool_pre_ping=True,
    )
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def admin_session_factory(admin_engine):
    return async_sessionmaker(admin_engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


def _headers(tenant_id: UUID, user_id: UUID) -> dict:
    payload = {
        "tid": str(tenant_id),
        "sub": str(user_id),
        "actor_type": "USER",
        "scopes": ["*"],
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return {"Authorization": f"Bearer {token}"}


async def _seed_tenant(factory, role_code: str = "agent") -> dict:
    tenant_id, user_id, org_id, property_id, deal_id = (
        uuid4(), uuid4(), uuid4(), uuid4(), uuid4(),
    )
    async with factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'seed')"),
            {"t": str(tenant_id), "u": str(tenant_id)},
        )
        await session.execute(
            text(
                "INSERT INTO public.tenants (tenant_id, name, tenant_type, status) "
                "VALUES (:t, :n, 'AGENCY', 'ACTIVE')"
            ),
            {"t": str(tenant_id), "n": f"Posting {tenant_id.hex[:8]}"},
        )
        await session.execute(
            text(
                "INSERT INTO public.users (user_id, email, first_name, last_name, is_active, is_verified) "
                "VALUES (:u, :e, 'Posting', 'Author', true, true)"
            ),
            {"u": str(user_id), "e": f"posting_{tenant_id.hex[:8]}@example.com"},
        )
        await session.execute(
            text(
                """
                INSERT INTO app.organizations
                    (organization_id, tenant_id, name, legal_name, inn, legal_form,
                     legal_address, created_by, updated_by)
                VALUES (:o, :t, :n, :n, :inn, 'LLC', '{}'::jsonb, :u, :u)
                """
            ),
            {
                "o": str(org_id),
                "t": str(tenant_id),
                "n": f"Org {org_id.hex[:8]}",
                "inn": f"{abs(hash(str(org_id))) % 10**10:010d}",
                "u": str(user_id),
            },
        )
        await session.execute(
            text(
                "INSERT INTO public.organization_members (id, organization_id, user_id, role_code, status) "
                "VALUES (:mid, :o, :u, :r, 'active')"
            ),
            {"mid": str(uuid4()), "o": str(org_id), "u": str(user_id), "r": role_code},
        )
        await session.execute(
            text(
                """
                INSERT INTO app.properties (property_id, tenant_id, cadastral_number, property_type,
                    status, address_raw, address_parsed, total_area)
                VALUES (:p, :t, :cad, 'APARTMENT', 'ACTIVE', 'Posting address',
                        '{}'::jsonb, 50.0)
                """
            ),
            {
                "p": str(property_id),
                "t": str(tenant_id),
                "cad": f"50:01:{abs(hash(str(property_id))) % 10**7:07d}:1",
            },
        )
        await session.execute(
            text(
                """
                INSERT INTO app.deals (deal_id, tenant_id, deal_number, deal_stage,
                    property_id, lead_agent_id, transaction_price, version, created_by, updated_by)
                VALUES (:d, :t, :n, 'INITIATION', :p, :u, 1000000.00, 1, :u, :u)
                """
            ),
            {
                "d": str(deal_id),
                "t": str(tenant_id),
                "n": f"D-{deal_id.hex[:10]}",
                "p": str(property_id),
                "u": str(user_id),
            },
        )
        await session.commit()
    return {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "organization_id": org_id,
        "property_id": property_id,
        "deal_id": deal_id,
        "headers": _headers(tenant_id, user_id),
    }


async def _count_rows(factory, tenant_id: UUID) -> tuple[int, int, int]:
    async with factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(tenant_id), "u": str(tenant_id)},
        )
        entries = (
            await session.execute(
                text("SELECT count(*) FROM app.ledger_entries WHERE tenant_id = :t"),
                {"t": str(tenant_id)},
            )
        ).scalar_one()
        legs = (
            await session.execute(
                text(
                    "SELECT count(*) FROM app.posting_legs pl "
                    "JOIN app.ledger_entries le ON le.ledger_entry_id = pl.ledger_entry_id "
                    "WHERE le.tenant_id = :t"
                ),
                {"t": str(tenant_id)},
            )
        ).scalar_one()
        keys = (
            await session.execute(
                text("SELECT count(*) FROM app.posting_idempotency_keys WHERE tenant_id = :t"),
                {"t": str(tenant_id)},
            )
        ).scalar_one()
    return entries, legs, keys


def _body(deal_id: UUID | None = None) -> dict:
    return {
        "description": "Оплата по договору",
        "deal_id": str(deal_id) if deal_id else None,
        "legs": [
            {"account_number": "51", "debit_amount": "500000.00", "credit_amount": "0.00"},
            {"account_number": "62", "debit_amount": "0.00", "credit_amount": "500000.00"},
        ],
    }


async def _post(client, headers, key: str, body: dict):
    return await client.post(
        "/api/v1/accounting/postings",
        json=body,
        headers={**headers, "Idempotency-Key": key},
    )


async def test_posting_is_created_and_persisted(client, admin_session_factory):
    seed = await _seed_tenant(admin_session_factory)
    response = await _post(client, seed["headers"], "key-create-0001", _body(seed["deal_id"]))

    assert response.status_code == 201, response.text
    payload = response.json()
    assert payload["total_debit"] == payload["total_credit"] == "500000.00"

    entries, legs, keys = await _count_rows(admin_session_factory, seed["tenant_id"])
    assert (entries, legs, keys) == (1, 2, 1)


async def test_repeat_returns_saved_result_without_second_entry(client, admin_session_factory):
    seed = await _seed_tenant(admin_session_factory)
    body = _body(seed["deal_id"])
    first = await _post(client, seed["headers"], "key-replay-001", body)
    second = await _post(client, seed["headers"], "key-replay-001", body)

    assert first.status_code == 201
    assert second.status_code == 200, second.text
    assert second.headers.get("Idempotent-Replayed") == "true"
    assert second.json() == first.json()
    assert await _count_rows(admin_session_factory, seed["tenant_id"]) == (1, 2, 1)


async def test_same_key_with_other_payload_is_409(client, admin_session_factory):
    seed = await _seed_tenant(admin_session_factory)
    first = await _post(client, seed["headers"], "key-conflict-01", _body(seed["deal_id"]))
    other = _body(seed["deal_id"])
    other["description"] = "Другое описание"
    second = await _post(client, seed["headers"], "key-conflict-01", other)

    assert first.status_code == 201
    assert second.status_code == 409, second.text
    assert second.json()["code"] == "IDEMPOTENCY_KEY_REUSED"
    assert await _count_rows(admin_session_factory, seed["tenant_id"]) == (1, 2, 1)


async def test_fingerprint_is_stored_and_normalises_the_payload(client, admin_session_factory):
    seed = await _seed_tenant(admin_session_factory)
    body = _body(seed["deal_id"])
    first = await _post(client, seed["headers"], "key-fingerprint", body)
    assert first.status_code == 201, first.text

    async with admin_session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'verify')"),
            {"t": str(seed["tenant_id"]), "u": str(seed["tenant_id"])},
        )
        stored = (
            await session.execute(
                text(
                    "SELECT request_fingerprint FROM app.posting_idempotency_keys "
                    "WHERE tenant_id = :t AND idempotency_key = 'key-fingerprint'"
                ),
                {"t": str(seed["tenant_id"])},
            )
        ).scalar_one()

    assert len(stored) == 64 and all(c in "0123456789abcdef" for c in stored)

    # Same business content, different formatting and key order: same fingerprint,
    # so the replay answers 200 with the saved body instead of 409.
    reformatted = {
        "legs": [
            {"credit_amount": 0, "debit_amount": "500000", "account_number": "51"},
            {"credit_amount": "500000", "debit_amount": 0, "account_number": "62"},
        ],
        "deal_id": str(seed["deal_id"]),
        "description": body["description"],
    }
    second = await _post(client, seed["headers"], "key-fingerprint", reformatted)
    assert second.status_code == 200, second.text
    assert second.headers.get("Idempotent-Replayed") == "true"
    assert await _count_rows(admin_session_factory, seed["tenant_id"]) == (1, 2, 1)


async def test_reserved_key_without_response_is_not_replayed(client, admin_session_factory):
    seed = await _seed_tenant(admin_session_factory)
    async with admin_session_factory() as session:
        await session.execute(
            text("SELECT app.bind_session(:t, :u, 'SERVICE', 'seed')"),
            {"t": str(seed["tenant_id"]), "u": str(seed["tenant_id"])},
        )
        await session.execute(
            text(
                "INSERT INTO app.posting_idempotency_keys "
                "(tenant_id, operation, idempotency_key, request_fingerprint, state) "
                "VALUES (:t, 'record_posting', 'key-orphan', :f, 'IN_PROGRESS')"
            ),
            {"t": str(seed["tenant_id"]), "f": "0" * 64},
        )
        await session.commit()

    response = await _post(client, seed["headers"], "key-orphan", _body(seed["deal_id"]))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "IDEMPOTENCY_KEY_IN_PROGRESS"
    assert await _count_rows(admin_session_factory, seed["tenant_id"]) == (0, 0, 1)


async def test_concurrent_repeats_create_exactly_one_posting(client, admin_session_factory):
    seed = await _seed_tenant(admin_session_factory)
    body = _body(seed["deal_id"])
    responses = await asyncio.gather(
        *[
            _post(client, seed["headers"], "key-race-000001", body)
            for _ in range(10)
        ]
    )
    statuses = sorted(r.status_code for r in responses)
    assert statuses.count(201) == 1, statuses
    assert statuses.count(200) == 9, statuses
    assert await _count_rows(admin_session_factory, seed["tenant_id"]) == (1, 2, 1)


async def test_same_key_in_two_tenants_does_not_conflict(client, admin_session_factory):
    a = await _seed_tenant(admin_session_factory)
    b = await _seed_tenant(admin_session_factory)
    first = await _post(client, a["headers"], "key-shared-0001", _body(a["deal_id"]))
    second = await _post(client, b["headers"], "key-shared-0001", _body(b["deal_id"]))

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert await _count_rows(admin_session_factory, a["tenant_id"]) == (1, 2, 1)
    assert await _count_rows(admin_session_factory, b["tenant_id"]) == (1, 2, 1)


async def test_foreign_deal_answers_404_and_writes_nothing(client, admin_session_factory):
    a = await _seed_tenant(admin_session_factory)
    b = await _seed_tenant(admin_session_factory)
    response = await _post(client, b["headers"], "key-foreign-001", _body(a["deal_id"]))

    assert response.status_code == 404, response.text
    assert response.json()["code"] == "POSTING_REFERENCE_NOT_FOUND"
    assert await _count_rows(admin_session_factory, b["tenant_id"]) == (0, 0, 0)
    assert await _count_rows(admin_session_factory, a["tenant_id"]) == (0, 0, 0)


async def test_foreign_posting_read_answers_404(client, admin_session_factory):
    a = await _seed_tenant(admin_session_factory)
    b = await _seed_tenant(admin_session_factory)
    created = await _post(client, a["headers"], "key-read-000001", _body(a["deal_id"]))
    entry_id = created.json()["id"]

    response = await client.get(
        f"/api/v1/accounting/postings/{entry_id}", headers=b["headers"]
    )
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "POSTING_NOT_FOUND"

    own = await client.get(
        f"/api/v1/accounting/postings/{entry_id}", headers=a["headers"]
    )
    assert own.status_code == 200, own.text


async def test_missing_key_is_400_and_writes_nothing(client, admin_session_factory):
    seed = await _seed_tenant(admin_session_factory)
    response = await client.post(
        "/api/v1/accounting/postings", json=_body(seed["deal_id"]), headers=seed["headers"]
    )
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "IDEMPOTENCY_KEY_INVALID"
    assert await _count_rows(admin_session_factory, seed["tenant_id"]) == (0, 0, 0)


@pytest.mark.parametrize(
    "legs",
    [
        [{"account_number": "51", "debit_amount": "100.00", "credit_amount": "0.00"}],
        [
            {"account_number": "51", "debit_amount": "100.00", "credit_amount": "0.00"},
            {"account_number": "62", "debit_amount": "0.00", "credit_amount": "90.00"},
        ],
        [
            {"account_number": "51", "debit_amount": "0.00", "credit_amount": "0.00"},
            {"account_number": "62", "debit_amount": "0.00", "credit_amount": "0.00"},
        ],
    ],
)
async def test_incomplete_postings_are_422(client, admin_session_factory, legs):
    seed = await _seed_tenant(admin_session_factory)
    body = {"description": "Неполная", "deal_id": str(seed["deal_id"]), "legs": legs}
    response = await _post(client, seed["headers"], "key-broken-0001", body)

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "POSTING_INCOMPLETE"
    assert await _count_rows(admin_session_factory, seed["tenant_id"]) == (0, 0, 0)


async def test_errors_are_rfc7807_problem_details(client, admin_session_factory):
    seed = await _seed_tenant(admin_session_factory)
    response = await _post(client, seed["headers"], "x", _body(seed["deal_id"]))

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("application/problem+json")
    problem = response.json()
    assert set(problem) >= {"type", "title", "status", "detail", "code"}
    assert problem["type"] == "invalid-request"


async def test_viewer_is_forbidden(client, admin_session_factory):
    seed = await _seed_tenant(admin_session_factory, role_code="viewer")
    response = await _post(client, seed["headers"], "key-viewer-0001", _body(seed["deal_id"]))

    assert response.status_code == 403, response.text
    assert response.json()["code"] == "POSTING_FORBIDDEN"
    assert await _count_rows(admin_session_factory, seed["tenant_id"]) == (0, 0, 0)


async def test_missing_bearer_is_401(client):
    response = await client.post(
        "/api/v1/accounting/postings",
        json=_body(),
        headers={"Idempotency-Key": "key-anon-000001"},
    )
    assert response.status_code in (401, 403), response.text
