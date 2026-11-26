"""Tenant context propagation & actor attribution models."""
from dataclasses import dataclass, field
from typing import Optional, List
from uuid import UUID
import contextvars

@dataclass(frozen=True)
class TenantContext:
    """Immutable context holding active tenant, actor attribution, and security scopes."""
    tenant_id: UUID
    user_id: Optional[UUID] = None
    actor_type: str = "USER"  # 'USER' | 'SERVICE' | 'WORKER'
    service_id: Optional[str] = None
    scopes: List[str] = field(default_factory=list)

    def validate_actor_attribution(self) -> None:
        """Validate strict actor attribution matching ck_audit_actor_attribution constraint.
        
        Invariant:
        - If actor_type == 'USER': user_id must be provided; service_id MUST BE NULL.
        - If actor_type in ('SERVICE', 'WORKER'): user_id MUST BE NULL; service_id must be provided.
        """
        if self.actor_type == "USER":
            if not self.user_id or self.service_id is not None:
                raise ValueError("Actor type USER requires user_id and strictly NULL service_id")
        elif self.actor_type in ("SERVICE", "WORKER"):
            if self.user_id is not None or not self.service_id or not self.service_id.strip():
                raise ValueError(f"Actor type {self.actor_type} requires strictly NULL user_id and valid service_id")
        else:
            raise ValueError(f"Invalid actor_type: '{self.actor_type}'. Must be 'USER', 'SERVICE' or 'WORKER'")


_current_tenant_ctx: contextvars.ContextVar[Optional[TenantContext]] = contextvars.ContextVar(
    "current_tenant_ctx", default=None
)


def get_current_tenant_context() -> Optional[TenantContext]:
    """Retrieve the currently bound tenant context for the active async task."""
    return _current_tenant_ctx.get()
