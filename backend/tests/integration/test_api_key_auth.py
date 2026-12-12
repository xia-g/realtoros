"""API-key authentication against a real PostgreSQL database.

Requires a database built by ``backend/scripts/bootstrap_test_db.py`` (canonical
bootstrap + DDL 090–117 + seed) and runs the FastAPI app with the runtime role:

    REALTOROS_APIKEY_TEST_DSN=postgresql://postgres@127.0.0.1:5432/<db> \
    DATABASE_URL=postgresql+asyncpg://<db>_rls@127.0.0.1:5432/<db> \
    pytest backend/tests/integration/test_api_key_auth.py
"""

from __future__ import annotations

import os
import uuid

import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.core.auth.api_keys import generate_api_key, hash_api_key
from backend.main import create_app

ADMIN_DSN = os.environ.get("REALTOROS_APIKEY_TEST_DSN", "").strip()
pytestmark = pytest.mark.skipif(
    not ADMIN_DSN,
    reason="REALTOROS_APIKEY_TEST_DSN is not set (bootstrapped PostgreSQL required)",
)

RUN_TAG = f"pytest-apikey-{uuid.uuid4().hex[:10]}"
_TRACKED: list[uuid.UUID] = []
ADMIN_EMAIL = "admin@realtoros.local"


def _connect():
    return psycopg2.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))


def _identity() -> dict:
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT u.user_id, lm.tenant_id, lm.organization_id, lm.role_code
            FROM public.users u
            CROSS JOIN LATERAL app.login_membership(u.user_id) lm
            WHERE u.email = %s
            ORDER BY lm.organization_id
            LIMIT 1
            """,
            (ADMIN_EMAIL,),
        )
        row = cur.fetchone()
    assert row is not None, "seeded admin has no active membership"
    return {"user_id": row[0], "tenant_id": row[1],
            "organization_id": row[2], "role_code": row[3]}


def _insert_key(secret: str, name: str, *, expires_at=None, revoked: bool = False,
                track: bool = True) -> uuid.UUID:
    identity = _identity()
    with _connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO public.api_keys
                (tenant_id, user_id, name, key_prefix, key_hash,
                 expires_at, revoked_at, created_by)
            VALUES (%s, %s, %s, %s, %s, %s, CASE WHEN %s THEN now() END, %s)
            RETURNING key_id
            """,
            (identity["tenant_id"], identity["user_id"], name, secret[:12],
             hash_api_key(secret), expires_at, revoked, identity["user_id"]),
        )
        key_id = cur.fetchone()[0]
    if track:
        _TRACKED.append(key_id)
    return key_id


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app()) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def admin_key() -> str:
    secret, _ = generate_api_key()
    key_id = _insert_key(secret, f"{RUN_TAG}-admin", track=False)
    yield secret
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM public.api_keys WHERE key_id = %s", (key_id,))


@pytest.fixture(autouse=True)
def cleanup():
    yield
    if not _TRACKED:
        return
    with _connect() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM public.api_keys WHERE key_id = ANY(%s::uuid[])",
                    ([str(k) for k in _TRACKED],))
    _TRACKED.clear()


def _hdr(secret: str) -> dict[str, str]:
    return {"X-API-Key": secret}


class TestAPIKeyAuth:
    def test_valid_key_authenticates_and_lists_keys(self, client, admin_key):
        response = client.get("/api/v1/api-keys", headers=_hdr(admin_key))
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        listed = [item for item in items if item["key_prefix"] == admin_key[:12]]
        assert listed, "the key that authenticated the call must be listed"

    def test_invalid_key_is_401(self, client):
        response = client.get("/api/v1/api-keys", headers=_hdr("reos_not_a_real_key"))
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "INVALID_API_KEY"

    def test_revoked_key_is_401(self, client):
        secret, _ = generate_api_key()
        _insert_key(secret, f"{RUN_TAG}-revoked", revoked=True)
        assert client.get("/api/v1/api-keys", headers=_hdr(secret)).status_code == 401

    def test_expired_key_is_401(self, client):
        secret, _ = generate_api_key()
        _insert_key(secret, f"{RUN_TAG}-expired", expires_at="2020-01-01T00:00:00Z")
        assert client.get("/api/v1/api-keys", headers=_hdr(secret)).status_code == 401

    def test_created_key_works_and_revocation_takes_effect(self, client, admin_key):
        created = client.post(
            "/api/v1/api-keys",
            headers=_hdr(admin_key),
            json={"name": f"{RUN_TAG}-created", "scopes": ["read", "write"]},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        secret, key_id = body["key"], body["api_key"]["key_id"]
        assert secret.startswith("reos_")
        assert body["api_key"]["scopes"] == ["read", "write"]

        # The freshly minted key authenticates on its own.
        assert client.get("/api/v1/api-keys", headers=_hdr(secret)).status_code == 200

        revoked = client.delete(f"/api/v1/api-keys/{key_id}", headers=_hdr(secret))
        assert revoked.status_code == 200
        assert client.get("/api/v1/api-keys", headers=_hdr(secret)).status_code == 401

    def test_create_rejects_unknown_user(self, client, admin_key):
        response = client.post(
            "/api/v1/api-keys",
            headers=_hdr(admin_key),
            json={"name": f"{RUN_TAG}-baduser", "user_id": str(uuid.uuid4())},
        )
        assert response.status_code == 400
        assert response.json()["detail"]["code"] == "API_KEY_MEMBERSHIP_NOT_FOUND"

    def test_secret_and_hash_are_never_listed(self, client, admin_key):
        response = client.get("/api/v1/api-keys", headers=_hdr(admin_key))
        assert response.status_code == 200
        assert admin_key not in response.text
        assert hash_api_key(admin_key) not in response.text

    def test_requests_without_credentials_are_still_403(self, client):
        assert client.get("/api/v1/api-keys").status_code == 403
