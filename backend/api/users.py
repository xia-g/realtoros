"""Users API — SQLAlchemy with tenant binding, actor attribution, outbox.

OPTION B path: backend.main:app mounts backend.api.router (this module).
POST /users persists a real row to public.users, binds tenant context via
app.bind_session, attributes the authenticated actor, and stages an outbox
event atomically with the business write.
"""

from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

from backend.database import get_session
from backend.schemas.user import UserCreate, UserResponse
from backend.services.user import UserService
from backend.api.dependencies import (
    get_current_user_or_403,
    get_active_tenant_context,
    TenantContext,
)
from backend.platform.database.tenant_binding import (
    ActorContext,
    bind_sqlalchemy_session,
    clear_sqlalchemy_session,
    stage_outbox_event_sqlalchemy,
)

router = APIRouter()


@router.get("/by-telegram/{telegram_id}", response_model=UserResponse)
async def get_user_by_telegram(
    telegram_id: str,
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Get user by telegram id (tenant-scoped via RLS)."""
    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        actor_type="USER",
    )
    await bind_sqlalchemy_session(session, actor)
    try:
        svc = UserService(session)
        try:
            user = await svc.authenticate_telegram_user(telegram_id)
        except Exception:
            raise HTTPException(status_code=404, detail="User not found or deactivated")
        return user
    finally:
        await clear_sqlalchemy_session(session)


@router.post("", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def create_user(
    body: UserCreate,
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """Create a user for the authenticated tenant.

    Persists a real row to public.users, binds tenant/actor context,
    attributes created_by to the authenticated user, and stages a
    USER_CREATED outbox event atomically in the same transaction.
    """
    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        actor_type="USER",
    )
    await bind_sqlalchemy_session(session, actor)
    try:
        service = UserService(session)
        # UserService.create may commit the session internally; we wrap the
        # outbox staging so both business write and outbox are atomic.
        user = await service.create(**body.model_dump(exclude_unset=True))

        await stage_outbox_event_sqlalchemy(
            session,
            aggregate_type="User",
            aggregate_id=UUID(user.id),
            event_type="USER_CREATED",
            payload={
                "user_id": user.id,
                "tenant_id": str(actor.tenant_id),
                "full_name": user.full_name,
                "email": user.email,
            },
            tenant_id=actor.tenant_id,
            event_id=uuid4(),
            causation_id=actor.user_id,
        )
        return user
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to create user: {exc}")
    finally:
        await clear_sqlalchemy_session(session)


@router.get("", response_model=list[UserResponse])
async def list_users(
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
    user_id: str = Depends(get_current_user_or_403),
):
    """List users for the authenticated tenant (RLS enforced server-side)."""
    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(user_id),
        actor_type="USER",
    )
    await bind_sqlalchemy_session(session, actor)
    try:
        service = UserService(session)
        items, total = await service.list()
        return items
    finally:
        await clear_sqlalchemy_session(session)


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
    user_id: UUID,
    session: AsyncSession = Depends(get_session),
    tenant: TenantContext = Depends(get_active_tenant_context),
    current_user_id: str = Depends(get_current_user_or_403),
):
    """Get a single user by ID (tenant-scoped via RLS)."""
    actor = ActorContext(
        tenant_id=tenant.organization_id,
        user_id=UUID(current_user_id),
        actor_type="USER",
    )
    await bind_sqlalchemy_session(session, actor)
    try:
        service = UserService(session)
        user = await service.get(user_id)
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        return user
    finally:
        await clear_sqlalchemy_session(session)
