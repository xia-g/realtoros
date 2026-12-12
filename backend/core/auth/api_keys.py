"""API-key primitives for machine access (DDL 117).

An API key is an opaque secret (``reos_`` + 43 url-safe characters) whose
SHA-256 hash is the only stored form. Resolution goes through the
``app.authenticate_api_key`` SECURITY DEFINER function, which returns the key
only while it is not revoked/expired and its user still holds an active
membership in the key's tenant.

The HTTP layer turns a valid key into a short-lived JWT with the same claims
the login endpoint issues, so every existing authorization dependency keeps
working unchanged and the key itself never travels further than the resolver.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt

from backend.config import settings
from backend.platform.database.asyncpg_pool import acquire_connection, release_connection

API_KEY_HEADER = "X-API-Key"
#: Visual prefix kept in the database for support ("which key is this?").
API_KEY_MARKER = "reos_"
#: Characters shown in ``key_prefix``: marker plus 7 random characters.
KEY_PREFIX_LENGTH = 12


@dataclass(frozen=True)
class APIKeyPrincipal:
    """The identity a valid API key resolves to."""

    key_id: UUID
    key_name: str
    user_id: UUID
    tenant_id: UUID
    organization_id: UUID
    role_code: str

    def as_scope_state(self) -> dict[str, str]:
        return {
            "key_id": str(self.key_id),
            "key_name": self.key_name,
            "user_id": str(self.user_id),
            "tenant_id": str(self.tenant_id),
            "organization_id": str(self.organization_id),
            "role_code": self.role_code,
        }


def generate_api_key() -> tuple[str, str]:
    """Return ``(secret, key_prefix)``; the secret is shown to the caller once."""

    secret_value = API_KEY_MARKER + secrets.token_urlsafe(32)
    return secret_value, secret_value[:KEY_PREFIX_LENGTH]


def hash_api_key(raw_key: str) -> str:
    """Lowercase hex SHA-256, the only form the database ever sees."""

    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


async def resolve_api_key(raw_key: str | None) -> APIKeyPrincipal | None:
    """Resolve a presented secret; ``None`` means invalid, expired or revoked."""

    if not raw_key:
        return None
    candidate = raw_key.strip()
    if not candidate or len(candidate) > 256:
        return None

    connection = await acquire_connection()
    try:
        row = await connection.fetchrow(
            "SELECT key_id, key_name, user_id, tenant_id, organization_id, role_code"
            " FROM app.authenticate_api_key($1)",
            hash_api_key(candidate),
        )
    finally:
        await release_connection(connection)

    if row is None:
        return None
    return APIKeyPrincipal(
        key_id=row["key_id"],
        key_name=row["key_name"],
        user_id=row["user_id"],
        tenant_id=row["tenant_id"],
        organization_id=row["organization_id"],
        role_code=row["role_code"],
    )


def mint_access_token(principal: APIKeyPrincipal) -> str:
    """Mint an internal access token carrying the key's identity."""

    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(principal.user_id),
        "role": principal.role_code or "",
        "tid": str(principal.tenant_id),
        "oid": str(principal.organization_id),
        "akid": str(principal.key_id),
        "auth": "api_key",
        "iat": now,
        "exp": now + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
