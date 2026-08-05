"""Automation Bounded Context — contract foundation (S1).

Stdlib-only package: ports, service contracts, domain primitives, SLA deadline
spec and v1 policy registry. No infrastructure imports, no persistence, no
scheduler/workers (freeze b5-automation-freeze.md I16–I31, plan S1).

Submodules:
- errors.py    — stable contract error types (G0-B / org / lifecycle / concurrency)
- domain/      — lifecycle enums + value objects (OrganizationId, IdempotencyKey, …)
- sla/         — SlaDeadline value object + adapter Protocol (I19, exclusive next-day UTC boundary)
- ports.py     — integration ports (membership reader, assignment, roles, workflow,
                 notification, SLA read, audit, clock)
- contracts.py — service contracts (S1–S8) + outbound event payload contracts
- policy.py    — v1 code-level trigger→action policy registry (AutomationPolicyService)
"""

from __future__ import annotations

__version__ = "0.1.0"
