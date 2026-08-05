"""Automation domain package — primitives shared by contracts, ports and persistence.

Stdlib-only. Persistence-facing values follow freeze §4 (VARCHAR + CHECK, no PG
enums) and plan §5 state machines.
"""

from __future__ import annotations
