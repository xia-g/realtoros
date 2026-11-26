"""Role-based access control and scope evaluator."""
from typing import List, Set
from backend.platform.session.context import TenantContext
from backend.platform.errors.base import TenantAccessDeniedError


class RBACEvaluator:
    """Evaluates whether the caller context possesses required roles/scopes."""

    @staticmethod
    def require_scope(ctx: TenantContext, required_scope: str) -> None:
        """Assert that tenant context possesses the specific scope."""
        if required_scope not in ctx.scopes and "*" not in ctx.scopes:
            raise TenantAccessDeniedError(f"Missing required permission scope: '{required_scope}'")

    @staticmethod
    def require_any_scope(ctx: TenantContext, scopes: List[str]) -> None:
        """Assert that tenant context possesses at least one of the listed scopes."""
        caller_scopes: Set[str] = set(ctx.scopes)
        if "*" in caller_scopes:
            return
        if not caller_scopes.intersection(set(scopes)):
            raise TenantAccessDeniedError(f"Operation requires one of the following scopes: {scopes}")
