"""Exceptions for accounting orchestrator."""

from __future__ import annotations


class OrchestratorError(Exception):
    """Base exception for orchestrator errors."""


class StaleLeaseError(OrchestratorError):
    """Raised when an operation is rejected due to a stale fencing token or expired lease."""


class ClaimError(OrchestratorError):
    """Raised when an event claim operation encounters an error."""


class LeaseRenewalError(OrchestratorError):
    """Raised when lease renewal fails or is rejected."""
