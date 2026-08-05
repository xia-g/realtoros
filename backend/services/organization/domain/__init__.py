"""Organization Membership domain package — enums, models, errors, state machine.

Stdlib-only. Persistence-facing values follow ADR-054 §5.1 (VARCHAR + CHECK, no
PG enums) and freeze §4/§5 state machine. Values in this package are the
canonical Organization Domain contract (NOT automation).
"""

from __future__ import annotations
