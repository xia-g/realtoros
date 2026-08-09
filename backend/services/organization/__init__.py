"""Organization Membership — contracts and domain primitives (ADR-054, OM.P0).

Organization Domain-owned (context #3, NOT automation). Stdlib-only package:
frozen dataclasses, lifecycle state machine, role registry and integration
ports. No infrastructure imports, no persistence (repositories live in OM.P2),
no API (OM.P4/P5).

Frozen contracts (freeze org-membership-freeze.md I16–I30):
- public.organization_members is the ONLY canonical user<->org membership
  source (I16); UNIQUE(organization_id, user_id) (I17).
- OrganizationMembershipService is the sole writer (I18) — this package carries
  the domain model + state machine the service applies; persistence is OM.P2.
- org/user immutable (I19); no hard delete, final state = archived (I20).
- Status machine v1: active/suspended/revoked/archived (I21) — invited and
  reactivate are DEFERRED (freeze §4, proposal §7), DO NOT implement.
- Optimistic concurrency: version incremented on every mutation (I22).
- Org-isolation: every query is org-scoped by construction (I23); ports take
  organization_id as a mandatory argument (proposal §11).
- No role inference from global `roles` (I25) — OrganizationRoleRegistry is the
  only source of org role codes.
- System-actor policy (I28): SYSTEM_USER_ID never gets a membership row;
  validate_member(org, system) -> False; system actions carry actor=system.

Naming seam (frozen B5 S1 contract): the automation-facing port DTOs
(MemberRef/Membership/ValidationResult) use `role_key` — the signature frozen in
backend/services/automation/ports.py (39864c5, automation I16–I31). The domain
model and DDL use `role_code` (ADR-054 §5.1). The mapping happens in the reader
adapter (OM.P3); ports here MUST keep `role_key` or the automation contract
changes without an ADR (freeze §16).
"""

from __future__ import annotations

__version__ = "0.1.0"
