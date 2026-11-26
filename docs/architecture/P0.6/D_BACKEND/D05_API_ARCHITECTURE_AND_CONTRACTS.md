# D05 — API Architecture & Contracts

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D05  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-001`, `ADR-P0.6-D-004`, `ADR-P0.6-D-007`  
**Reconciliation Target:** `C04 §15 assumption 2` (Elimination of client X-Tenant-ID header override; JWT-only tenant resolution)

---

## 1. RESTful API Philosophy & Conventions

The REALTOROS HTTP API is built with **FastAPI** adhering to clean RESTful design and Pydantic v2 data validation schemas.

### 1.1 URI Path & Versioning Conventions
- **Base Path:** `/api/v1`
- **Domain Resource Plurality:** Resources use lowercase plural nouns:
  - `/api/v1/clients` (D03 CRM)
  - `/api/v1/properties` (D05 Property)
  - `/api/v1/listings` (D06 Listing)
  - `/api/v1/deals` (D07 Deals)
  - `/api/v1/documents` (D09 Documents)
  - `/api/v1/accounting/journal-entries` (D13 Accounting)
- **Sub-Resource Nesting:** Limited to 1 level of nesting for tightly coupled child entities:
  - `/api/v1/deals/{deal_id}/parties`
  - `/api/v1/documents/{document_id}/versions`
- **Actions / State Transitions:** Executed via explicit POST endpoints with verb slugs:
  - `POST /api/v1/deals/{deal_id}/advance-stage`
  - `POST /api/v1/documents/{document_id}/sign`
  - `POST /api/v1/listings/{listing_id}/publish`

---

## 2. FastAPI Dependency Injection Pipeline

Every authenticated request passes through a standardized, secure dependency chain:

```mermaid
sequenceDiagram
    autonumber
    actor Client as HTTP Client
    participant Router as FastAPI Router
    participant AuthDep as get_tenant_context()
    participant DBLifecycle as get_session()
    participant DB as PostgreSQL 17

    Client->>Router: POST /api/v1/deals (Bearer JWT)
    Router->>AuthDep: Validate JWT & Extract Claims
    Note over AuthDep: tenant_id derived SOLELY from JWT tid claim (No header override)
    AuthDep->>AuthDep: Verify Active Membership Entitlement
    AuthDep->>Router: TenantContext(tenant_id, user_id, actor_type, service_id)
    
    Router->>DBLifecycle: Request DB Connection
    DBLifecycle->>DB: Checkout connection from pool
    DBLifecycle->>DB: BEGIN; SELECT app.bind_session(tenant_id, user_id, actor_type, service_id);
    Note over DB: RLS Context Activated
    DBLifecycle->>Router: AsyncSession bound to Tenant
    
    Router->>Router: Execute Command Handler
    Router->>DBLifecycle: Commit Transaction
    DBLifecycle->>DB: COMMIT; (Transaction GUCs reset)
    Router-->>Client: 201 Created (DealResponseDTO)
```

### 2.1 Dependency Hierarchy & JWT-Only Tenant Resolution (D1-MED-01)
In strict accordance with Package C (`C04 §15 assumption 2`), **client-supplied `X-Tenant-ID` headers are strictly forbidden from overriding authenticated tenancy**. The active tenant ID is derived exclusively from cryptographically verified JWT claims:

```python
from fastapi import Depends, Header, HTTPException, status
from uuid import UUID
from typing import Optional
from backend.platform.session.context import TenantContext
from backend.platform.auth.token import verify_jwt_token
from backend.platform.errors.base import SecurityError

async def get_tenant_context(
    authorization: str = Header(...)
) -> TenantContext:
    """Validate Bearer token and construct TenantContext strictly from claims.
    
    Client headers (e.g. X-Tenant-ID) are NOT permitted to override the token's tid.
    Switching active tenant workspaces requires issuing a tenant-scoped token.
    """
    claims = verify_jwt_token(authorization)
    
    tenant_id_str = claims.get("tid")
    if not tenant_id_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing mandatory active tenant claim (tid)"
        )
    tenant_id = UUID(tenant_id_str)
    
    user_id = UUID(claims["sub"]) if claims.get("sub") else None
    actor_type = claims.get("actor_type", "USER")
    service_id = claims.get("service_id")
    
    # Enforce actor attribution invariant
    if actor_type == "USER" and not user_id:
        raise HTTPException(status_code=401, detail="USER actor requires valid user_id")
    if actor_type in ("SERVICE", "WORKER") and not service_id:
        raise HTTPException(status_code=401, detail="SERVICE/WORKER actor requires valid service_id")
    
    return TenantContext(
        tenant_id=tenant_id,
        user_id=user_id if actor_type == "USER" else None,
        actor_type=actor_type,
        service_id=service_id if actor_type in ("SERVICE", "WORKER") else None,
        scopes=claims.get("scopes", [])
    )
```

---

## 3. Standard Request & Response Schemas (Pydantic v2)

All API schemas inherit from `BaseSchema` configured with `extra = 'forbid'` to prevent parameter injection:

```python
from pydantic import BaseModel, ConfigDict
from typing import Generic, TypeVar, List

T = TypeVar("T")

class BaseSchema(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        populate_by_name=True,
        extra="forbid"
    )

class PageEnvelope(BaseSchema, Generic[T]):
    items: List[T]
    total: int
    page: int
    size: int
    has_more: bool

class ErrorResponseEnvelope(BaseSchema):
    type: str                  # URI reference to problem type
    title: str                 # Short human-readable summary
    status: int                # HTTP status code
    detail: str                # Specific explanation of occurrence
    instance: str              # URI of specific request instance
    code: str                  # Machine-readable error code (e.g. DEAL_ALREADY_CLOSED)
    invalid_params: List[dict] # Validation errors if applicable
```

---

## 4. Standard HTTP Status Code Contracts

| HTTP Status | Semantic Usage in REALTOROS |
|---|---|
| **200 OK** | Successful read (`GET`), update (`PUT`/`PATCH`), or non-creation action (`POST`). |
| **201 Created** | Successful creation of a new aggregate root (`POST`), includes `Location` header. |
| **204 No Content** | Successful deletion (`DELETE`) or empty command completion. |
| **400 Bad Request** | Malformed JSON or invalid syntax. |
| **401 Unauthorized** | Missing, expired, or invalid JWT signature. |
| **403 Forbidden** | Valid JWT, but actor lacks permission or attempt to access another tenant's data. |
| **404 Not Found** | Aggregate with given ID does not exist in the caller's tenant. |
| **409 Conflict** | Optimistic concurrency collision (`version` mismatch) or uniqueness constraint breach. |
| **422 Unprocessable** | Semantic validation error (Pydantic failure, domain invariant violated). |
| **42501 DB Error** | PostgreSQL RLS policy violation intercepted and mapped deterministically to 403 or 500. |
| **500 Internal Error** | Unhandled server failure with unique correlation ID. |
