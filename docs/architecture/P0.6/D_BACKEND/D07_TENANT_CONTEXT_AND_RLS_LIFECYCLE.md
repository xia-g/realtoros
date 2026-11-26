# D07 — Tenant Context & PostgreSQL RLS Lifecycle

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D07  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-004`, `ADR-P0.6-C-002`  
**Reconciliation Target:** `C04 §3.3`, `C10 §6`, `C15 §5` (R2-RR2 unambiguous `bind_session` overloads and 42501 mapping)

---

## 1. Single-Schema Multi-Tenancy & Row-Level Security

REALTOROS strictly implements single-schema multi-tenancy enforced by PostgreSQL Row-Level Security (RLS), as specified in Package C (`C04_TENANCY_AND_RLS_ARCHITECTURE.md`, `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md`, and `C15_PACKAGE_D_HANDOFF.md`).

### 1.1 The Authoritative `app.bind_session` Signatures & Overloads (D1-CRIT-01)
In strict alignment with the R2-RR2 verified database contracts, PostgreSQL exposes two unambiguous overloads:

```sql
-- 1. Primary 4-Parameter Contract (No default arguments, unambiguous dispatch)
app.bind_session(
    p_tenant_id  uuid,             -- Mandatory, NOT NULL
    p_user_id    uuid,             -- Mandatory for USER; MUST BE NULL for SERVICE/WORKER
    p_actor_type text,             -- 'USER' | 'SERVICE' | 'WORKER'
    p_service_id text              -- MUST BE NULL for USER; Mandatory for SERVICE/WORKER
) RETURNS void;

-- 2. Convenience 3-Parameter Contract (For human user sessions)
app.bind_session(
    p_tenant_id  uuid,             -- Mandatory, NOT NULL
    p_user_id    uuid,             -- Mandatory, NOT NULL
    p_actor_type text DEFAULT 'USER'
) RETURNS void;
```

### 1.2 The Four Sanctioned Calling Conventions

| # | Use Case | Call Signature / Syntax | Notes |
|---|---|---|---|
| **1** | **Human User (Explicit 4-arg)** | `app.bind_session(tenant_id, user_id, 'USER', NULL)` | Standard human web session. Satisfies `ck_audit_actor_attribution`. |
| **2** | **Service / Worker (4-arg)** | `app.bind_session(tenant_id, NULL, 'SERVICE', service_id)` | Background AI or OCR task. `user_id` strictly NULL; `service_id` provided. |
| **3** | **Human Convenience (3-arg)** | `app.bind_session(tenant_id, user_id, 'USER')` | Dispatches to 3-parameter overload. `service_id` defaults to NULL in DB. |
| **4** | **Human Default (2-arg)** | `app.bind_session(tenant_id, user_id)` | Dispatches to 3-parameter overload with default `'USER'`. |

Calling `bind_session` with `user_id != NULL` when `actor_type IN ('SERVICE', 'WORKER')` raises `23514 check_violation` (`ck_audit_actor_attribution`) and is strictly forbidden.

### 1.3 PgBouncer Transaction Pooling Compatibility (D1-MED-03)
The backend connects through PgBouncer operating in **transaction pooling** mode:
1. `app.bind_session` internally executes `set_config(..., is_local => true)`.
2. All session GUCs (`app.current_tenant_id`, `app.current_user_id`, `app.current_actor_type`, `app.current_service_id`) are **transaction-local**.
3. Upon `COMMIT` or `ROLLBACK`, the settings are automatically discarded by PostgreSQL.
4. **Clean Checkout Guarantee:** Every newly borrowed connection socket begins with completely empty tenant context. No GUC can leak across pooled checkouts.

---

## 2. Python / SQLAlchemy Transaction Context Manager (D1-CRIT-01 & D1-MED-03)

The session lifecycle is encapsulated in `TenantSessionManager`. The Python caller maps actor types to parameters deterministically:

```python
import contextvars
from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional
from uuid import UUID
from dataclasses import dataclass
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy import text
from backend.platform.errors.base import DatabaseSecurityError, MissingContextError

@dataclass(frozen=True)
class TenantContext:
    tenant_id: UUID
    user_id: Optional[UUID] = None
    actor_type: str = "USER"            # 'USER' | 'SERVICE' | 'WORKER'
    service_id: Optional[str] = None
    scopes: list[str] = None

    def validate_actor_attribution(self) -> None:
        if self.actor_type == "USER":
            if not self.user_id or self.service_id:
                raise ValueError("USER actor requires user_id and NULL service_id")
        elif self.actor_type in ("SERVICE", "WORKER"):
            if self.user_id or not self.service_id:
                raise ValueError(f"{self.actor_type} requires NULL user_id and valid service_id")
        else:
            raise ValueError(f"Invalid actor_type: {self.actor_type}")

_current_tenant_ctx: contextvars.ContextVar[Optional[TenantContext]] = contextvars.ContextVar(
    "current_tenant_ctx", default=None
)

class TenantSessionManager:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    @asynccontextmanager
    async def session(self, ctx: TenantContext) -> AsyncGenerator[AsyncSession, None]:
        """Open an AsyncSession, execute app.bind_session prologue, and manage transaction.
        
        Strict context cleanup ordering:
        1. ContextVar set.
        2. Transaction BEGIN.
        3. bind_session executed.
        4. Application work yielded.
        5. Transaction COMMIT or ROLLBACK.
        6. ContextVar reset in finally block (guaranteed before connection release).
        """
        ctx.validate_actor_attribution()
        token = _current_tenant_ctx.set(ctx)
        
        async with self._session_factory() as session:
            async with session.begin():
                try:
                    # Execute primary 4-parameter overload with exact actor mapping
                    await session.execute(
                        text("""
                            SELECT app.bind_session(
                                p_tenant_id  => :tenant_id,
                                p_user_id    => :user_id,
                                p_actor_type => :actor_type,
                                p_service_id => :service_id
                            )
                        """),
                        {
                            "tenant_id": str(ctx.tenant_id),
                            "user_id": str(ctx.user_id) if ctx.actor_type == "USER" else None,
                            "actor_type": ctx.actor_type,
                            "service_id": ctx.service_id if ctx.actor_type in ("SERVICE", "WORKER") else None,
                        }
                    )
                    yield session
                except Exception as exc:
                    # Explicit transaction rollback before releasing connection
                    await session.rollback()
                    raise
                finally:
                    # Guaranteed ContextVar reset AFTER rollback/commit, before connection return
                    _current_tenant_ctx.reset(token)
```

---

## 3. Deterministic Error Mapping for SQLSTATE 42501 (D1-HIGH-01)

Per `C15 §5.2`, PostgreSQL raises error code `42501` (`insufficient_privilege`) under three distinct scenarios. The application middleware inspects the error detail and maps it deterministically:

```mermaid
flowchart TD
    ERR["PostgreSQL SQLSTATE 42501 Raised"] --> DETECT{"Inspect Error Origin"}
    
    DETECT -->|"Origin: app.require_tenant_id() (No session bound)"| CASE1["Missing Session Context (Server Defect)"]
    DETECT -->|"Origin: WITH CHECK violation (Target != Bound Tenant)"| CASE2["Cross-Tenant Mutation Attempt"]
    DETECT -->|"Origin: Table/Role privilege revocation"| CASE3["Insufficient Role Privilege"]
    
    CASE1 --> RESP1["HTTP 500 Internal Server Error<br>(Log CRITICAL + Correlation ID, NEVER retry)"]
    CASE2 --> RESP2["HTTP 403 Forbidden<br>(Client visible denial: Access Denied)"]
    CASE3 --> RESP3["HTTP 403 Forbidden<br>(Client visible denial: Forbidden)"]
```

### 3.1 Middleware Mapping Implementation
```python
from asyncpg.exceptions import InsufficientPrivilegeError
from fastapi.responses import JSONResponse
import logging

logger = logging.getLogger("backend.platform.session")

async def rls_exception_middleware(request, call_next):
    try:
        return await call_next(request)
    except Exception as exc:
        orig = getattr(exc, "orig", exc)
        if isinstance(orig, InsufficientPrivilegeError) or getattr(orig, "sqlstate", None) == "42501":
            msg = str(orig)
            correlation_id = request.headers.get("X-Correlation-ID", "unknown")
            
            # Case 1: Missing Session Context (Server-Side Bug)
            if "app.require_tenant_id" in msg or "missing tenant context" in msg.lower():
                logger.critical(
                    "CRITICAL: Database statement executed without app.bind_session prologue! "
                    "Correlation: %s, Path: %s, Error: %s",
                    correlation_id, request.url.path, msg
                )
                return JSONResponse(
                    status_code=500,
                    content={
                        "type": "https://errors.realtoros.ru/errors/internal-server-error",
                        "title": "Internal Server Error",
                        "status": 500,
                        "detail": "An internal database context error occurred.",
                        "correlation_id": correlation_id
                    }
                )
            
            # Case 2: Cross-Tenant Breach Attempt or Role Privilege Revocation
            logger.warning(
                "Access denied by database security policy. Correlation: %s, Path: %s",
                correlation_id, request.url.path
            )
            return JSONResponse(
                status_code=403,
                content={
                    "type": "https://errors.realtoros.ru/errors/forbidden",
                    "title": "Access Denied",
                    "status": 403,
                    "detail": "You do not have permission to access or modify this resource.",
                    "correlation_id": correlation_id
                }
            )
        raise
```

### 3.2 Security Invariant: Zero Data Leakage
The response returned to the client in Case 2 or 3 **never exposes internal database table names, column names, or tenant identifiers**.

---

## 4. Unbound Worker Exceptions (Background Daemons)

Per `C04 §8.2` and `C15 §5.3`:
- **The Outbox Publisher Worker does NOT invoke `bind_session`.**
- It runs under dedicated database role `outbox_publisher` without tenant context.
- Its access is bounded exclusively to `outbox.claim_batch()` and `outbox.mark_published()`, which execute as `SECURITY DEFINER` functions with `search_path = pg_catalog, pg_temp`.
- No application web worker or API request is ever permitted to run unbound.
