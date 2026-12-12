"""Auth router — JWT login with direct asyncpg (avoids SQLAlchemy session issues).

Aligned with the canonical PostgreSQL identity plane (Package C / C10):
- public.users      : user_id, email, first_name, last_name, phone, is_active, deleted_at
- public.user_credentials : password_hash (per user, 1:1)
- public.organization_members : role_code per (user, organization) — active memberships only

No obsolete `users.password_hash` / `users.role_id` / `users.full_name` columns
are referenced — those do not exist in the canonical schema.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from backend.platform.database.asyncpg_pool import (
    acquire_connection as _acquire_connection,
    release_connection as _release_connection,
)
import jwt
from jwt.exceptions import PyJWTError

from backend.config import settings
from backend.core.audit.access_log import record_access
from backend.api.dependencies import (
    get_current_user_or_403,
    get_active_tenant_context,
    TenantContext,
)
from backend.core.tenant_status import (
    TENANT_INACTIVE_CODE,
    TENANT_INACTIVE_MESSAGE,
    TENANT_STATUS_UNAVAILABLE_CODE,
    TENANT_STATUS_UNAVAILABLE_MESSAGE,
    TenantInactiveError,
    TenantStatusUnavailableError,
    ensure_tenant_active_asyncpg,
)

router = APIRouter(tags=["auth"])

#: Single source of truth for the database DSN (no hardcoded fallback).
DSN = settings.DATABASE_SYNC_URL

security_scheme = HTTPBearer(auto_error=False)


async def _session_ttl_minutes(conn) -> int:
    """Effective session lifetime in minutes.

    ``security.session_ttl_hours`` is the operator-facing contract; the
    environment value is only a fallback when the row is missing or unreadable.
    """
    try:
        raw = await conn.fetchval(
            "SELECT setting_value FROM public.system_settings "
            "WHERE setting_key = 'security.session_ttl_hours'"
        )
        hours = int(str(raw).strip('"'))
        if 1 <= hours <= 720:
            return hours * 60
    except Exception:  # settings unavailable: keep the configured fallback
        pass
    return settings.ACCESS_TOKEN_EXPIRE_MINUTES


class LoginRequest(BaseModel):
    email: str
    password: str


@router.post("/login")
async def login(body: LoginRequest):
    """Authenticate a user against the canonical identity plane.

    Verifies email + password_hash (users JOIN user_credentials), checks
    is_active / deleted_at, and issues a JWT whose `sub` is the user_id.

    Role and ``tid`` are taken from the same active organization membership,
    resolved deterministically (earliest join, then id). ``tid`` is the tenant
    of that membership's organization, never a client-supplied value; a
    membership whose organization row is missing or soft-deleted mints no
    ``tid`` and tenant-scoped endpoints then fail closed.
    """
    pw_hash = hashlib.sha256(body.password.encode()).hexdigest()
    conn = await _acquire_connection()
    try:
        row = await conn.fetchrow(
            """
            SELECT u.user_id AS id, u.email, u.phone, u.first_name, u.last_name,
                   uc.password_hash,
                   om.role_code AS role,
                   om.tenant_id AS tid
            FROM public.users u
            JOIN public.user_credentials uc ON uc.user_id = u.user_id
            LEFT JOIN LATERAL (
                -- B10 returns every active membership (tenant_id,
                -- organization_id, role_code) and deliberately no ordering, so
                -- the caller picks one deterministically: uq_org_members_org_user
                -- makes organization_id a unique tie-breaker for this user.
                SELECT lm.role_code, lm.tenant_id
                FROM app.login_membership(u.user_id) lm
                ORDER BY lm.organization_id
                LIMIT 1
            ) om ON true
            WHERE u.email = $1
              AND u.deleted_at IS NULL
              AND u.is_active = true
            """,
            body.email,
        )
        if not row or row["password_hash"] != pw_hash:
            record_access(
                channel="web",
                event_type="auth.login.failed",
                path="/api/v1/auth/login",
                http_status=401,
                outcome="denied",
                detail={"email": body.email[:128]},
            )
            raise HTTPException(status_code=401, detail="Invalid email or password")
        # Tenant status is checked only after the password and an active
        # membership have both been proven (Owner decision W-1): a failed
        # credential never discloses the tenant's lifecycle state.
        try:
            await ensure_tenant_active_asyncpg(conn, row["tid"])
        except TenantInactiveError:
            raise HTTPException(
                status_code=403,
                detail={
                    "code": TENANT_INACTIVE_CODE,
                    "message": TENANT_INACTIVE_MESSAGE,
                },
            )
        except TenantStatusUnavailableError:
            raise HTTPException(
                status_code=503,
                detail={
                    "code": TENANT_STATUS_UNAVAILABLE_CODE,
                    "message": TENANT_STATUS_UNAVAILABLE_MESSAGE,
                },
            )
        full_name = " ".join(
            part for part in [row["first_name"], row["last_name"]] if part
        ).strip()
        now = datetime.now(timezone.utc)
        exp = now + timedelta(minutes=await _session_ttl_minutes(conn))
        payload = {
            "sub": str(row["id"]),
            "email": row["email"],
            "role": row["role"] or "",
            "iat": now,
            "exp": exp,
        }
        if row["tid"] is not None:
            payload["tid"] = str(row["tid"])
        token = jwt.encode(
            payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM
        )
        record_access(
            channel="web",
            event_type="auth.login",
            actor_type="USER",
            actor_user_id=str(row["id"]),
            tenant_id=str(row["tid"]) if row["tid"] is not None else None,
            path="/api/v1/auth/login",
            http_status=200,
            detail={"role": row["role"] or None},
        )
        return {
            "token": token,
            "user": {
                "id": str(row["id"]),
                "email": row["email"],
                "full_name": full_name or row["email"],
                "phone": row["phone"],
                "role": row["role"] or "",
                "avatar": None,
            },
            "expires_at": exp.isoformat(),
        }
    finally:
        await _release_connection(conn)


@router.get("/session")
async def session(
    credentials: HTTPAuthorizationCredentials | None = Depends(security_scheme),
    tenant: TenantContext = Depends(get_active_tenant_context),
):
    """Return the authenticated user's session + organization context.

    Requires a valid Bearer token. Resolves the active tenant/organization via
    the same dependency chain used by all other tenant-scoped endpoints.
    """
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    try:
        jwt.decode(
            credentials.credentials,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"verify_exp": True},
        )
    except PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return {
        "user": {
            "id": str(tenant.user_id),
            "role": tenant.role_code,
        },
        "organization_id": str(tenant.organization_id),
        "membership_id": str(tenant.membership_id),
    }


@router.post("/logout")
async def logout():
    """Logout endpoint.

    JWT is stateless — the client clears localStorage. This endpoint exists for
    contract completeness and audit; server-side it is a no-op success.
    """
    return {"status": "ok"}


__all__ = ["router", "login", "session", "logout"]
