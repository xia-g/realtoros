"""Request-scoped tenant binding for the knowledge-runtime HTTP surface.

The tenant comes only from the verified server context (JWT ``tid`` claim,
resolved by ``get_active_tenant_context``); it is bound into the knowledge
persistence layer for the duration of the request. Endpoints never accept a
tenant from the request payload.

Applied at router level, so every endpoint in a knowledge router runs with the
tenant bound or fails closed before touching the store.
"""
from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends, HTTPException, Request

from backend.api.dependencies import TenantContext, get_active_tenant_context


def _tenant_context_module(request: Request):
    module = getattr(request.app.state, "knowledge_tenant_context", None)
    if module is None:
        raise HTTPException(status_code=503, detail="Knowledge Runtime not available")
    return module


async def bind_knowledge_tenant(
    request: Request,
    tenant: TenantContext = Depends(get_active_tenant_context),
) -> AsyncIterator[None]:
    """Bind the caller's verified tenant for the whole request."""
    module = _tenant_context_module(request)
    tenant_id = str(tenant.tenant_id) if tenant.tenant_id else None
    if tenant_id is None:
        raise HTTPException(status_code=403, detail="Tenant context required")
    with module.bind_tenant(tenant_id):
        yield
