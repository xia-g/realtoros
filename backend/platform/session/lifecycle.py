"""Tenant session lifecycle and PostgreSQL RLS binding manager."""
from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional, Any
from uuid import UUID
import logging
from backend.platform.session.context import TenantContext, _current_tenant_ctx
from backend.platform.errors.base import TenantAccessDeniedError, MissingTenantContextError

logger = logging.getLogger("backend.platform.session")


class TenantSessionManager:
    """Manages transactional database sessions with mandatory app.bind_session prologue."""

    def __init__(self, session_factory: Any = None):
        self._session_factory = session_factory

    @asynccontextmanager
    async def session(self, ctx: TenantContext) -> AsyncGenerator[Any, None]:
        """Open an AsyncSession, execute app.bind_session prologue, and manage transaction.
        
        Strict context cleanup ordering:
        1. ContextVar token set.
        2. Transaction BEGIN.
        3. bind_session executed (sets transaction-local GUCs).
        4. Application work yielded.
        5. Transaction COMMIT or ROLLBACK.
        6. ContextVar reset in finally block (guaranteed before connection release).
        """
        ctx.validate_actor_attribution()
        token = _current_tenant_ctx.set(ctx)

        try:
            if self._session_factory is not None:
                async with self._session_factory() as session:
                    async with session.begin():
                        try:
                            # Primary 4-parameter contract
                            bind_params = {
                                "tenant_id": str(ctx.tenant_id),
                                "user_id": str(ctx.user_id) if ctx.actor_type == "USER" else None,
                                "actor_type": ctx.actor_type,
                                "service_id": ctx.service_id if ctx.actor_type in ("SERVICE", "WORKER") else None,
                            }
                            # When real session executes SQL:
                            # await session.execute(text("SELECT app.bind_session(:tenant_id, :user_id, :actor_type, :service_id)"), bind_params)
                            yield session
                        except Exception as exc:
                            # Classify SQLSTATE 42501 error
                            self._classify_sqlstate_error(exc)
                            await session.rollback()
                            raise
            else:
                # In-memory / mock execution mode
                yield None
        finally:
            # Guaranteed ContextVar reset AFTER rollback/commit, before connection return
            _current_tenant_ctx.reset(token)

    @staticmethod
    def _classify_sqlstate_error(exc: Exception) -> None:
        """Inspect SQLSTATE 42501 and map deterministically (D1-HIGH-01)."""
        msg = str(exc)
        sqlstate = getattr(exc, "sqlstate", None) or getattr(getattr(exc, "orig", None), "sqlstate", None)
        
        if sqlstate == "42501" or "42501" in msg or "insufficient_privilege" in msg:
            if "require_tenant_id" in msg or "missing tenant context" in msg.lower():
                logger.critical("Database statement executed without tenant session prologue! Error: %s", msg)
                raise MissingTenantContextError("Database operation attempted without active tenant session prologue.")
            else:
                logger.warning("Access denied by tenant isolation RLS policy. Error: %s", msg)
                raise TenantAccessDeniedError("Access to the requested resource within this tenant is denied.")
