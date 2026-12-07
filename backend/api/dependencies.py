"""FastAPI dependency injection container.

Provides database sessions, current user context, and other
shared dependencies used across route handlers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncGenerator, Optional
from uuid import UUID

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.api.routes.auth_mcp import get_current_mcp_user, get_current_tenant_claim, MCPUser
from backend.database import async_session_factory
from backend.config import settings
from backend.infrastructure.organization.repositories.membership_repository import (
    SQLAlchemyOrganizationMembershipRepository,
)
from backend.services.organization.repositories import OrganizationMembershipRepository
from backend.core.tenant_status import (
    TENANT_INACTIVE_CODE,
    TENANT_INACTIVE_MESSAGE,
    TENANT_STATUS_UNAVAILABLE_CODE,
    TENANT_STATUS_UNAVAILABLE_MESSAGE,
    TenantInactiveError,
    TenantStatusUnavailableError,
    ensure_tenant_active,
)

# JWT security scheme (auto_error=False for optional auth)
security_scheme = HTTPBearer(auto_error=False)


async def get_session(
    credentials: HTTPAuthorizationCredentials | None = Depends(security_scheme),
) -> AsyncGenerator[AsyncSession, None]:
    """Provide an async database session per request.

    Delegates to the central dependency so the token's tenant is bound before
    any tenant-scoped query runs (see ``backend.database.get_session``).
    """
    from backend.database import get_session as _get_session

    async for session in _get_session(credentials):
        yield session


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(security_scheme),
) -> str | None:
    """
    Resolve the current authenticated user ID.
    
    This is a legacy wrapper that returns the user_id string.
    For new endpoints, use get_current_mcp_user() from auth_mcp.py instead.
    
    Returns:
        str | None: user_id if authenticated, None if not authenticated
    """
    # For backward compatibility, we can either:
    # 1. Call get_current_mcp_user and extract user_id
    # 2. Keep the stub behavior for now
    
    # Since we're implementing JWT authentication, let's use it
    from backend.api.routes.auth_mcp import get_current_mcp_user as get_mcp_user
    
    mcp_user = await get_mcp_user(credentials)
    
    if mcp_user:
        return mcp_user.user_id
    else:
        # Return None if not authenticated (auto_error=False behavior)
        return None


async def get_current_user_or_403(
    credentials: HTTPAuthorizationCredentials | None = Depends(security_scheme),
) -> str:
    """
    Resolve the current authenticated user ID, raise 403 if not authenticated.
    
    This is a stricter version that requires authentication.
    """
    user_id = await get_current_user(credentials)
    
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authentication required. Please provide a valid Bearer token.",
        )
    
    return user_id


async def get_current_mcp_user_for_api(
    credentials: HTTPAuthorizationCredentials | None = Depends(security_scheme),
) -> Optional[MCPUser]:
    """
    Get MCP user context for API endpoints.
    
    This is the recommended way to get authenticated user context
    for new endpoints.
    """
    return await get_current_mcp_user(credentials)


# ── Tenant Context & Authorization (ADR-054 / Sprint B-01A) ───────────────────

@dataclass(frozen=True, slots=True)
class TenantContext:
    """Active tenant authorization context for the authenticated user.
    
    Attributes:
        user_id: Authenticated user ID (from JWT sub).
        organization_id: Organization ID for tenant-scoped operations.
        role_code: User's role code within the organization.
        membership_id: Specific membership record ID.
    """

    user_id: UUID
    organization_id: UUID
    role_code: str
    membership_id: UUID
    #: Signed ``tid`` claim of the same token. ``organization_id`` and
    #: ``tenant_id`` are different identifiers; this one is the only safe source
    #: for tenant-scoped writes and for binding the RLS GUC.
    tenant_id: UUID | None = None


async def get_membership_repository(
    session: AsyncSession = Depends(get_session),
) -> OrganizationMembershipRepository:
    """Provide an OrganizationMembershipRepository bound to the current session."""
    return SQLAlchemyOrganizationMembershipRepository(session)


async def _claim_memberships(
    session: AsyncSession, user_id: UUID, tenant_id: UUID
) -> list[Row]:
    """The caller's active memberships, read outside the claim's RLS scope.

    ``public.organization_members`` is RLS-scoped to the tenant bound from the
    token, so a membership in another tenant is invisible to the ORM read and a
    forged ``tid`` would look like "no memberships at all". ``app.login_membership``
    is SECURITY DEFINER (the same B10 mechanism the login path uses), so it
    answers for the verified user regardless of the bound tenant.

    - no active memberships at all -> 403 NO_ACTIVE_ORGANIZATION_MEMBERSHIP.
    - memberships exist, none for this ``tid`` -> 403 TENANT_MEMBERSHIP_MISMATCH.
    """
    rows = (
        await session.execute(
            text(
                "SELECT tenant_id, organization_id, role_code "
                "FROM app.login_membership(:u)"
            ),
            {"u": str(user_id)},
        )
    ).all()

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="NO_ACTIVE_ORGANIZATION_MEMBERSHIP",
        )

    matched = [r for r in rows if r.tenant_id == tenant_id]
    if not matched:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="TENANT_MEMBERSHIP_MISMATCH",
        )
    # Deterministic selection rule: ORDER BY organization_id LIMIT 1.
    return sorted(matched, key=lambda r: r.organization_id)


async def _resolve_active_tenant_context(
    user_id_raw: str,
    repo: OrganizationMembershipRepository,
    x_organization_id: str | None,
    tenant_id: UUID | None = None,
    session: AsyncSession | None = None,
) -> TenantContext:
    """
    Shared tenant-resolution core (Sprint B-01A contract, reused by Phase 4G S1).

    Contract & Invariants (Sprint B-01A):
    - User-first authentication: user is resolved from JWT sub.
    - Active memberships in public.organization_members determine access.
    - 0 active memberships -> 403 NO_ACTIVE_ORGANIZATION_MEMBERSHIP.
    - 1 active membership and no X-Organization-ID -> auto-selected.
    - >1 active memberships and no X-Organization-ID -> 400 ORGANIZATION_CONTEXT_REQUIRED.
      IMPORTANT: Does NOT leak available organization IDs in response details.
    - If X-Organization-ID is provided:
        - Must be valid UUID format -> 400 INVALID_ORGANIZATION_ID_FORMAT.
        - Must match an ACTIVE membership of user -> 403 ORGANIZATION_MEMBERSHIP_FORBIDDEN.

    With a signed ``tid`` claim (``tenant_id``) and a ``session``, the memberships
    are first read through ``app.login_membership`` (SECURITY DEFINER) so the
    claim is proven against the caller's real memberships, not against what the
    claim's own RLS scope happens to expose: no membership for ``tid`` answers
    403 TENANT_MEMBERSHIP_MISMATCH, and the selected membership is the one with
    the smallest ``organization_id`` among those in the claim's tenant.
    """
    try:
        user_uuid = UUID(str(user_id_raw))
    except (ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="INVALID_USER_ID",
        )

    req_org_id: UUID | None = None
    if x_organization_id is not None and str(x_organization_id).strip() != "":
        try:
            req_org_id = UUID(str(x_organization_id).strip())
        except (ValueError, AttributeError):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="INVALID_ORGANIZATION_ID_FORMAT",
            )

    claim_memberships = (
        await _claim_memberships(session, user_uuid, tenant_id)
        if session is not None and tenant_id is not None
        else None
    )

    active_memberships = await repo.list_active_by_user(user_uuid)

    if claim_memberships is not None:
        allowed = {r.organization_id for r in claim_memberships}
        active_memberships = sorted(
            (m for m in active_memberships if m.organization_id in allowed),
            key=lambda m: m.organization_id,
        )
        if not active_memberships:
            # app.login_membership proved an active membership for this tenant,
            # but the request's own scope does not expose it: fail closed rather
            # than fall through to a different selection rule.
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="TENANT_MEMBERSHIP_MISMATCH",
            )

    if not active_memberships:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="NO_ACTIVE_ORGANIZATION_MEMBERSHIP",
        )

    if req_org_id is not None:
        matching = next((m for m in active_memberships if m.organization_id == req_org_id), None)
        if matching is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="ORGANIZATION_MEMBERSHIP_FORBIDDEN",
            )
        return TenantContext(
            user_id=user_uuid,
            organization_id=matching.organization_id,
            role_code=matching.role_code,
            membership_id=matching.id,
            tenant_id=tenant_id,
        )

    # req_org_id is None
    if claim_memberships is not None:
        # tid present: the approved selection rule is ORDER BY organization_id
        # LIMIT 1 among the memberships matching the claim's tenant.
        auto = active_memberships[0]
        return TenantContext(
            user_id=user_uuid,
            organization_id=auto.organization_id,
            role_code=auto.role_code,
            membership_id=auto.id,
            tenant_id=tenant_id,
        )

    if len(active_memberships) == 1:
        auto = active_memberships[0]
        return TenantContext(
            user_id=user_uuid,
            organization_id=auto.organization_id,
            role_code=auto.role_code,
            membership_id=auto.id,
            tenant_id=tenant_id,
        )

    # len(active_memberships) > 1 and no X-Organization-ID header:
    # Deterministic 400 without leaking the organization list
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="ORGANIZATION_CONTEXT_REQUIRED",
    )


async def assert_tenant_usable(session: AsyncSession, tenant_id: UUID | None) -> None:
    """P0-C1: the tenant must be ACTIVE on every authenticated request.

    The status is read through ``app.login_tenant_status`` (SECURITY DEFINER,
    owner has BYPASSRLS) so the narrow runtime role needs no grant on
    ``public.tenants``. Fail closed: a read error is 503, never a pass.
    """
    try:
        await ensure_tenant_active(session, tenant_id)
    except TenantInactiveError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": TENANT_INACTIVE_CODE,
                "message": TENANT_INACTIVE_MESSAGE,
            },
        )
    except TenantStatusUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": TENANT_STATUS_UNAVAILABLE_CODE,
                "message": TENANT_STATUS_UNAVAILABLE_MESSAGE,
            },
        )


async def get_active_tenant_context(
    user_id_raw: str = Depends(get_current_user_or_403),
    repo: OrganizationMembershipRepository = Depends(get_membership_repository),
    x_organization_id: str | None = Header(None, alias="X-Organization-ID"),
    tenant_id: UUID | None = Depends(get_current_tenant_claim),
    session: AsyncSession = Depends(get_session),
) -> TenantContext:
    """Resolve active tenant context for the authenticated user (HTTP dependency).

    The tenant status is re-read on every request: a tenant suspended after
    the JWT was minted loses access immediately, without waiting for expiry.
    """
    context = await _resolve_active_tenant_context(
        user_id_raw, repo, x_organization_id, tenant_id, session
    )
    await assert_tenant_usable(session, context.tenant_id)
    return context


async def membership_tenant_matches(
    session: AsyncSession, *, organization_id: UUID, tenant_id: UUID
) -> bool:
    """The one ``tid`` ↔ membership rule (P45-IR-04).

    ``tid`` names a tenant; ``organization_id`` names an organization inside it.
    They are different identifiers, so the pair is proven against
    ``app.organizations`` with both predicates plus the soft-delete guard. RLS
    already filters by tenant, and the explicit predicate keeps the rule true on
    a BYPASSRLS session as well. Every caller must use this function instead of
    writing the lookup again.
    """
    row = (
        await session.execute(
            text(
                "SELECT 1 FROM app.organizations "
                "WHERE organization_id = :oid AND tenant_id = :tid AND deleted_at IS NULL"
            ),
            {"oid": str(organization_id), "tid": str(tenant_id)},
        )
    ).first()
    return row is not None


async def assert_tenant_matches_membership(
    session: AsyncSession, tenant: TenantContext
) -> None:
    """Prove the signed ``tid`` claim names the tenant of the selected membership.

    ``organization_id`` and ``tenant_id`` are different identifiers: the claim
    is compared with ``app.organizations.tenant_id`` for the organization of
    the chosen membership (``membership_tenant_matches`` — the single rule),
    under the claim's own tenant scope (RLS GUC bound first). A mismatch —
    including an organization that is soft-deleted or belongs to another
    tenant — answers 403 ``TENANT_MEMBERSHIP_MISMATCH``.
    An absent ``tid`` is not elevated here: tenant-scoped handlers still fail
    closed through ``require_tenant_id``.
    """
    if tenant.tenant_id is None:
        return
    await session.execute(
        text("SELECT app.bind_session(:t, :u, 'USER', NULL)"),
        {"t": str(tenant.tenant_id), "u": str(tenant.user_id)},
    )
    if not await membership_tenant_matches(
        session,
        organization_id=tenant.organization_id,
        tenant_id=tenant.tenant_id,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="TENANT_MEMBERSHIP_MISMATCH",
        )


async def get_verified_tenant_context(
    tenant: TenantContext = Depends(get_active_tenant_context),
    session: AsyncSession = Depends(get_session),
) -> TenantContext:
    """Tenant context whose ``tid`` claim is cross-checked against membership."""
    await assert_tenant_matches_membership(session, tenant)
    return tenant


async def resolve_mcp_tenant_context(
    user: MCPUser,
    repo: OrganizationMembershipRepository,
    x_organization_id: str | None,
    session: AsyncSession | None = None,
) -> TenantContext:
    """
    Resolve tenant context for an MCP HTTP dispatch (Phase 4G S1 / SEC-01A).

    Reuses the already-authenticated ``MCPUser`` from the MCP auth dependency,
    so the JWT is decoded exactly once per request. Error semantics are
    identical to ``get_active_tenant_context``, including the SECURITY DEFINER
    membership read that proves a signed ``tid`` against the caller's real
    memberships instead of the claim's own RLS scope.
    """
    return await _resolve_active_tenant_context(
        user.user_id,
        repo,
        x_organization_id,
        UUID(user.tenant_id) if user.tenant_id else None,
        session,
    )


def require_tenant_id(tenant: TenantContext) -> UUID:
    """Return the tenant of a tenant-scoped write — the signed ``tid`` claim only.

    ``organization_id`` and ``tenant_id`` are different identifiers: an
    organization row *belongs to* a tenant, it is not one. Using the
    organization id as a tenant id silently targets a tenant that does not
    exist, so a missing claim fails closed instead.
    """
    if tenant.tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "TENANT_CONTEXT_REQUIRED",
                    "message": "The token carries no tenant claim (tid); tenant-scoped "
                    "writes need a tenant-scoped token.",
                }
            },
        )
    return tenant.tenant_id


__all__ = [
    "get_session",
    "get_current_user",
    "get_current_user_or_403",
    "get_current_mcp_user_for_api",
    "get_membership_repository",
    "get_active_tenant_context",
    "assert_tenant_usable",
    "require_tenant_id",
    "resolve_mcp_tenant_context",
    "TenantContext",
    "MCPUser",
]
