"""Centralized DSN validation and connection safety utilities.

This module provides a fail-closed DSN validation that all connection
factories must use before establishing database connections.

The guard validates the effective connection target (host, port, database)
against an allowlist of approved local disposable PostgreSQL instances.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse, parse_qs
from typing import Optional


@dataclass(frozen=True)
class AllowedTarget:
    """An approved database connection target."""
    host: str
    port: int
    database: str
    description: str = ""


# Allowlist of approved local disposable PostgreSQL instances
ALLOWED_TARGETS = [
    AllowedTarget(
        host="/tmp/hermes-p03-pg-GedB/sock",
        port=55450,
        database="realtoros_mig",
        description="P03 disposable PostgreSQL for B02-P1 Phase 4 testing",
    ),
    AllowedTarget(
        host="127.0.0.1",
        port=5432,
        database="realtoros",
        description="Development PostgreSQL used by backend.main:app via .env DATABASE_URL",
    ),
]


# Additional targets supplied by the operator, comma-separated as
# ``host:port/database`` (e.g. a fresh integration database or a staging
# instance). Empty or malformed entries are ignored, so the guard stays
# fail-closed: an unparseable entry never authorises anything.
ALLOWED_TARGETS_ENV = "REALTOROS_ALLOWED_DSN_TARGETS"


def _env_allowed_targets() -> list[AllowedTarget]:
    raw = os.environ.get(ALLOWED_TARGETS_ENV, "")
    targets: list[AllowedTarget] = []
    for chunk in raw.split(","):
        entry = chunk.strip()
        if not entry or "/" not in entry:
            continue
        address, _, database = entry.rpartition("/")
        host, _, port = address.rpartition(":")
        if not host or not port.isdigit() or not database:
            continue
        targets.append(
            AllowedTarget(
                host=host,
                port=int(port),
                database=database,
                description=f"operator allowlist ({ALLOWED_TARGETS_ENV})",
            )
        )
    return targets


class DSNGuardError(ValueError):
    """Raised when DSN validation fails."""
    pass


def parse_dsn(dsn: str) -> tuple[str, int, str]:
    """
    Parse a DSN string into (host, port, database).
    
    Handles both sync (postgresql://) and async (postgresql+asyncpg://) formats.
    Supports both hostname:port and Unix socket (host=/path) formats.
    
    Returns:
        Tuple of (host, port, database)
        
    Raises:
        DSNGuardError: If DSN cannot be parsed
    """
    try:
        parsed = urlparse(dsn)
        query = parse_qs(parsed.query)
        
        # Handle Unix socket path (host= in query params)
        host = query.get("host", [""])[0] or parsed.hostname or ""
        
        # Handle port
        port_str = query.get("port", [""])[0]
        if port_str:
            port = int(port_str)
        elif parsed.port:
            port = parsed.port
        else:
            port = 5432  # default PostgreSQL port

        # Loopback aliases (localhost / 127.0.0.1 / ::1) name the same server.
        if host in {"localhost", "127.0.0.1", "::1", "[::1]"}:
            host = "127.0.0.1"
        
        # Handle database from path
        database = parsed.path.lstrip("/") if parsed.path else ""
        
        return host, port, database
    except Exception as e:
        raise DSNGuardError(f"Failed to parse DSN: {e}")


def validate_dsn_target(
    dsn: str,
    allowed_targets: Optional[list[AllowedTarget]] = None,
) -> AllowedTarget:
    """
    Validate that a DSN resolves to an approved target.
    
    Args:
        dsn: Database connection string
        allowed_targets: List of allowed targets (defaults to ALLOWED_TARGETS)
        
    Returns:
        The matched AllowedTarget
        
    Raises:
        DSNGuardError: If DSN target is not in allowlist
    """
    if allowed_targets is None:
        allowed_targets = ALLOWED_TARGETS + _env_allowed_targets()
    
    host, port, database = parse_dsn(dsn)
    
    for target in allowed_targets:
        if (target.host == host and 
            target.port == port and 
            target.database == database):
            return target
    
    # Build informative error message
    allowed_strs = [f"{t.host}:{t.port}/{t.database}" for t in allowed_targets]
    raise DSNGuardError(
        f"DSN target not in allowlist: host={host}, port={port}, database={database}. "
        f"Allowed targets: {', '.join(allowed_strs)}"
    )


def validate_or_fail(dsn: str, context: str = "connection") -> AllowedTarget:
    """
    Validate DSN or raise DSNGuardError with context.
    
    Convenience function for connection factories.
    
    Args:
        dsn: Database connection string
        context: Description of what is making the connection (for error messages)
        
    Returns:
        The matched AllowedTarget
        
    Raises:
        DSNGuardError: If validation fails
    """
    return validate_dsn_target(dsn)


# For backward compatibility with existing validation code
def validate_dsn(
    dsn: str,
    expected_host: str,
    expected_port: str,
    expected_db: str,
) -> None:
    """
    Legacy validation function - maintained for compatibility.
    
    Validates that DSN matches specific expected values.
    """
    target = validate_dsn_target(dsn)
    if target.host != expected_host:
        raise ValueError(f"DSN host mismatch: expected {expected_host}, got {target.host}")
    if str(target.port) != expected_port:
        raise ValueError(f"DSN port mismatch: expected {expected_port}, got {target.port}")
    if target.database != expected_db:
        raise ValueError(f"DSN database mismatch: expected {expected_db}, got {target.database}")