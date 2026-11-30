"""MCP-specific authentication helpers.

This module provides JWT-based authentication for MCP endpoints.
"""

from __future__ import annotations

import logging
from typing import Any, Optional
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt.exceptions import PyJWTError
from pydantic import BaseModel

from backend.config import settings

logger = logging.getLogger(__name__)

# JWT security scheme
security = HTTPBearer(auto_error=False)


class MCPUser(BaseModel):
    """MCP user context."""
    user_id: str
    user_email: Optional[str] = None
    user_roles: list[str] = []
    # Server-side profile claim; only "full" and "read-only" are honoured.
    profile: str = "full"
    # Signed tenant claim (``tid``). It selects the tenant scope only; it never
    # grants a role or a permission.
    tenant_id: Optional[str] = None


async def get_current_mcp_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> MCPUser | None:
    """
    Validate JWT token for MCP requests.
    
    Returns MCPUser object with validated user_id, or None if token is missing
    (auto_error=False behavior).
    """
    if not credentials:
        # Token not provided, return None (will be treated as unauthenticated)
        return None
    
    try:
        # Decode JWT token
        token = credentials.credentials
        
        # Decode and validate token
        payload = jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"verify_exp": True},
        )
        
        # Extract user_id from token
        user_id = payload.get("sub")
        if user_id is None:
            logger.warning("MCP authentication failed: no 'sub' in token")
            return None
        
        user_id_str = str(user_id)
        # Extract optional email and roles (support both list 'roles' and scalar 'role')
        user_email = payload.get("email")
        roles = payload.get("roles")
        if roles is None:
            single_role = payload.get("role")
            user_roles = [str(single_role)] if single_role is not None else []
        elif isinstance(roles, list):
            user_roles = [str(r) for r in roles]
        elif isinstance(roles, str):
            user_roles = [roles]
        else:
            user_roles = []
        
        logger.info("MCP authentication successful for user_id=%s", user_id_str)
        
        profile = payload.get("mcp_profile")
        if profile not in {"full", "read-only"}:
            profile = "full"
        tenant_claim = payload.get("tid")
        return MCPUser(
            user_id=user_id_str,
            user_email=user_email,
            user_roles=user_roles,
            profile=profile,
            tenant_id=str(tenant_claim) if tenant_claim is not None else None,
        )
        
    except (PyJWTError, ValueError) as e:
        logger.warning("MCP authentication failed: %s", str(e))
        return None
    except Exception as e:
        logger.error("Unexpected error during MCP authentication: %s", str(e), exc_info=True)
        return None


async def get_current_mcp_user_or_403(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> MCPUser:
    """
    Validate JWT token for MCP requests, raise 403 if invalid.
    
    This is a stricter version that requires authentication.
    """
    user = await get_current_mcp_user(credentials)
    
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="MCP authentication required. Please provide a valid Bearer token.",
        )
    
    return user


async def get_current_tenant_claim(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> "UUID | None":
    """Return the signed ``tid`` tenant claim of the bearer token, if any.

    The claim is read from an already verified token; it only selects the tenant
    scope used to bind the RLS GUC before ``app.organizations`` is read. It never
    grants a role or a permission, and a malformed or absent claim is reported as
    ``None`` (the caller decides how to fail closed).
    """
    if credentials is None:
        return None
    try:
        payload = jwt.decode(
            credentials.credentials,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"verify_exp": True},
        )
    except Exception:  # noqa: BLE001 — authentication is enforced elsewhere
        return None
    raw = payload.get("tid")
    if raw is None:
        return None
    try:
        return UUID(str(raw))
    except (ValueError, AttributeError, TypeError):
        return None

def create_test_jwt_token(user_id: str, mcp_profile: str | None = None) -> str:
    """
    Create a test JWT token for development purposes.
    
    WARNING: This should NOT be used in production.
    """
    import time
    
    payload = {
        "sub": user_id,
        "email": f"{user_id}@example.com",
        "roles": ["mcp_user"],
        "exp": int(time.time()) + 3600,  # 1 hour expiration
        "iat": int(time.time()),
    }
    if mcp_profile is not None:
        payload["mcp_profile"] = mcp_profile
    
    token = jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token


# ── MCP Authentication Middleware (for future use) ───────────────────────────

class MCPSecurityMiddleware:
    """
    MCP security middleware for future use.
    
    This can be used to enforce MCP-specific security policies.
    """
    
    def __init__(self, allowed_roles: Optional[list[str]] = None):
        self.allowed_roles = allowed_roles or ["mcp_user"]
    
    async def __call__(
        self,
        user: MCPUser | None,
    ) -> MCPUser | None:
        """
        Check if user has required roles.
        """
        if user is None:
            return None
        
        # Check if user has at least one of the allowed roles
        if not any(role in self.allowed_roles for role in user.user_roles):
            logger.warning("MCP access denied: insufficient roles", user_id=user.user_id)
            return None
        
        return user


__all__ = [
    "get_current_mcp_user",
    "get_current_mcp_user_or_403",
    "MCPUser",
    "create_test_jwt_token",
]
