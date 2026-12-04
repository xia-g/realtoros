"""Request-scoped tenant for the knowledge persistence layer.

The tenant never comes from a request payload: the HTTP layer binds the value
it resolved from the verified server context (JWT ``tid`` claim) for the
duration of the request. Persistence code reads it from here, and an
explicitly passed tenant must match it.

Without a bound tenant every statement stays fail-closed: RLS sees no
``app.tenant_id``, writes raise on ``app.require_tenant_id()`` and reads return
nothing. Writes are stricter still: :func:`resolve_write_tenant` refuses to run
a single statement without a bound context, because an explicit tenant_id is
not proof of authority.
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Iterator

_current_tenant: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "knowledge_tenant_id", default=None
)


def current_tenant_id() -> str | None:
    """Return the tenant bound to the current request, if any."""
    return _current_tenant.get()


def resolve_tenant(explicit: str | None) -> str | None:
    """Resolve the effective tenant, rejecting a mismatch.

    An explicit value may only confirm the server-side context; it can never
    replace or widen it.
    """
    bound = _current_tenant.get()
    if explicit is not None and bound is not None and str(explicit) != str(bound):
        raise PermissionError(
            "explicit tenant_id does not match the request tenant context"
        )
    return explicit if explicit is not None else bound


def resolve_write_tenant(explicit: str | None) -> str:
    """Resolve the tenant for a write, refusing anything but a bound context.

    A revision is written only under a tenant bound from the verified server
    identity: an explicit value can confirm that bound tenant and nothing else.
    Without a bound context the write is rejected *before* any SQL runs, even
    when the caller passes an explicit tenant.
    """
    bound = _current_tenant.get()
    if bound is None:
        raise PermissionError(
            "write requires a bound request tenant context; "
            "bind_tenant() must be called from verified server identity"
        )
    if explicit is not None and str(explicit) != str(bound):
        raise PermissionError(
            "explicit tenant_id does not match the request tenant context"
        )
    return bound


@contextmanager
def bind_tenant(tenant_id: str | None) -> Iterator[None]:
    """Bind the verified request tenant for the duration of the block.

    The value must come from verified server identity or from a verified
    background-task context (authority check first, binding second) — never
    straight from request input.
    """
    token = _current_tenant.set(str(tenant_id) if tenant_id else None)
    try:
        yield
    finally:
        _current_tenant.reset(token)
