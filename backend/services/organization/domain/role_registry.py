"""Organization membership role registry (freeze §5, I25).

Code-level registry — the ONLY source of org role codes. NOT a DB CHECK
(freeze §5: codes are frozen in DDL only if they become stable; v1 keeps them
in code, PR-reviewed), NOT the global `roles` table (I25: no role inference).

v1 codes (proposal §6): manager, agent, admin, viewer. Extending requires a
PR review — never a silent DB change.
"""

from __future__ import annotations

from backend.services.organization.domain.errors import RoleNotFoundError

#: v1 org role codes (proposal §6, freeze §5). Fixed in code, PR-reviewed.
V1_ROLE_CODES: frozenset[str] = frozenset({"manager", "agent", "admin", "viewer"})


class OrganizationRoleRegistry:
    """Validates org membership role codes (I25) — no DB, no global roles."""

    def __init__(self, codes: frozenset[str] = V1_ROLE_CODES) -> None:
        self._codes = frozenset(codes)

    @property
    def codes(self) -> frozenset[str]:
        """All registered org role codes."""
        return self._codes

    def is_valid(self, role_code: str) -> bool:
        """True if the code is registered (no exception)."""
        return role_code in self._codes

    def validate(self, role_code: str) -> str:
        """Return the code if valid, else raise RoleNotFoundError (I25)."""
        if role_code not in self._codes:
            raise RoleNotFoundError(
                f"unknown org role code {role_code!r} (OrganizationRoleRegistry, I25)",
                details={"role_code": role_code, "known": sorted(self._codes)},
            )
        return role_code
