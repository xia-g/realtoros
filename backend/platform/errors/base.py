"""Standardized error hierarchy and RFC 7807 problem details."""
from typing import Optional, Dict, Any


class RealtorOSError(Exception):
    """Root domain and platform exception for REALTOROS."""
    def __init__(
        self,
        message: str,
        code: str = "INTERNAL_ERROR",
        status_code: int = 500,
        details: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}


class DomainInvariantError(RealtorOSError):
    """Raised when a business invariant is violated."""
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        super().__init__(
            message=message,
            code="DOMAIN_INVARIANT_VIOLATION",
            status_code=422,
            details=details,
        )


class ConcurrencyError(RealtorOSError):
    """Raised when optimistic locking check fails (VC-1)."""
    def __init__(self, message: str = "Concurrent modification detected. Please refresh and retry."):
        super().__init__(
            message=message,
            code="CONCURRENCY_CONFLICT",
            status_code=409,
        )


class EntityNotFoundError(RealtorOSError):
    """Raised when an aggregate or entity cannot be found within the tenant scope."""
    def __init__(self, entity_name: str, entity_id: Any):
        super().__init__(
            message=f"{entity_name} with id '{entity_id}' not found.",
            code="ENTITY_NOT_FOUND",
            status_code=404,
            details={"entity": entity_name, "id": str(entity_id)},
        )


class UnsupportedOperationError(RealtorOSError):
    """Raised when an operation has no meaning for the target table or aggregate."""
    def __init__(self, message: str):
        super().__init__(
            message=message,
            code="UNSUPPORTED_OPERATION",
            status_code=400,
            details={},
        )


class AuthenticationError(RealtorOSError):
    """Raised when user or service authentication fails."""
    def __init__(self, message: str = "Authentication credentials invalid or missing."):
        super().__init__(
            message=message,
            code="AUTHENTICATION_FAILED",
            status_code=401,
        )


class TenantAccessDeniedError(RealtorOSError):
    """Raised when tenant boundary or RLS policy rejects access."""
    def __init__(self, message: str = "Access to the requested resource within this tenant is denied."):
        super().__init__(
            message=message,
            code="ACCESS_DENIED",
            status_code=403,
        )


class MissingTenantContextError(RealtorOSError):
    """Critical server error: query attempted without active session context."""
    def __init__(self, message: str = "Database operation attempted without active tenant session prologue."):
        super().__init__(
            message=message,
            code="MISSING_TENANT_CONTEXT",
            status_code=500,
        )


class LegalGateBlockedError(RealtorOSError):
    """Raised when an autonomous AI operation is blocked by legal gates L-001..L-007."""
    def __init__(self, message: str, gate_id: Optional[str] = None):
        super().__init__(
            message=message,
            code="LEGAL_GATE_BLOCKED",
            status_code=403,
            details={"gate": gate_id} if gate_id else {},
        )


class AutonomyPolicyViolationError(RealtorOSError):
    """Raised when an AI operation exceeds allowed autonomy level or is prohibited (L5)."""
    def __init__(self, message: str = "Action violates AI autonomy policy."):
        super().__init__(
            message=message,
            code="AUTONOMY_VIOLATION",
            status_code=403,
        )
