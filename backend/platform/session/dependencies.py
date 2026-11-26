"""FastAPI security & tenant context injection dependencies."""
from fastapi import Header, HTTPException, status
from uuid import UUID
from typing import Optional
from backend.platform.session.context import TenantContext
from backend.platform.auth.token import verify_jwt_token


async def get_tenant_context(
    authorization: Optional[str] = Header(None)
) -> TenantContext:
    """Validate Bearer token and construct TenantContext strictly from verified JWT claims.
    
    Security Invariant (D1-MED-01):
    Client headers (e.g. X-Tenant-ID) are strictly forbidden from overriding the token's tid.
    Switching active tenant workspaces requires issuing a tenant-scoped token.
    """
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Bearer authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    raw_token = authorization.split("Bearer ", 1)[1].strip()
    claims = verify_jwt_token(raw_token)

    tenant_id_str = claims.get("tid")
    if not tenant_id_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing mandatory active tenant claim (tid)",
        )

    try:
        tenant_id = UUID(tenant_id_str)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid tenant identifier in token")

    sub_str = claims.get("sub")
    actor_type = claims.get("actor_type", "USER")
    service_id = claims.get("service_id")

    user_id = None
    if sub_str and actor_type == "USER":
        try:
            user_id = UUID(sub_str)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user identifier in token")

    ctx = TenantContext(
        tenant_id=tenant_id,
        user_id=user_id if actor_type == "USER" else None,
        actor_type=actor_type,
        service_id=service_id if actor_type in ("SERVICE", "WORKER") else None,
        scopes=claims.get("scopes", []),
    )

    try:
        ctx.validate_actor_attribution()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc))

    return ctx
