"""Legal validation gates L-001..L-007 fail-closed enforcement registry."""
from typing import Dict, Set, Tuple
from uuid import UUID
from backend.platform.errors.base import LegalGateBlockedError

# Seven unresolved legal validation requirements (ADR-P0.6-C-008, C14)
LEGAL_GATES = {
    "L-001": "152-FZ Personal Data Protection",
    "L-002": "115-FZ Anti-Money Laundering (AML) / Rosfinmonitoring",
    "L-003": "Rosreestr Electronic Registration Protocols",
    "L-004": "DKP Contract Standard Templates",
    "L-005": "Electronic Signature Validity",
    "L-006": "Document Retention Periods",
    "L-007": "Data Localization Compliance",
}

# Domains subject to legal gating
LEGAL_GATED_DOMAINS = {"D10", "D16"}  # D10 (Tax & Regulatory), D16 (Compliance)


class LegalGateRegistry:
    """Enforces fail-closed legal isolation for regulatory tools.
    
    Any tool belonging to D10 or D16 is unconditionally blocked from autonomous execution
    unless explicit specialist legal sign-off has been verified and recorded for that tenant.
    """

    def __init__(self):
        # Set of (domain_id, tenant_id) that have specialist legal sign-off
        self._recorded_signoffs: Set[Tuple[str, UUID]] = set()

    def record_signoff(self, domain_id: str, tenant_id: UUID) -> None:
        """Record specialist legal sign-off for a domain within a tenant."""
        self._recorded_signoffs.add((domain_id, tenant_id))

    def is_signoff_recorded(self, domain_id: str, tenant_id: UUID) -> bool:
        """Check whether specialist legal sign-off is recorded."""
        return (domain_id, tenant_id) in self._recorded_signoffs

    def assert_tool_executable(self, domain_id: str, tool_name: str, tenant_id: UUID) -> None:
        """Assert tool can execute without violating legal gates L-001..L-007."""
        if domain_id in LEGAL_GATED_DOMAINS:
            if not self.is_signoff_recorded(domain_id, tenant_id):
                gate_refs = ", ".join(LEGAL_GATES.keys())
                raise LegalGateBlockedError(
                    f"Tool '{tool_name}' in domain '{domain_id}' is blocked by legal validation gates ({gate_refs}) "
                    f"pending specialist legal review per Owner Decision P0.6-B.",
                    gate_id=domain_id,
                )
