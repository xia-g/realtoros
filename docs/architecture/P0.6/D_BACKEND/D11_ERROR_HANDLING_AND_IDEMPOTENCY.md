# D11 — Error Handling & Idempotency Architecture

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D11  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-007`

---

## 1. RFC 7807 Problem Details Standard

REALTOROS API strictly formats all error responses using the **RFC 7807 Problem Details for HTTP APIs** specification:

```json
{
  "type": "https://errors.realtoros.ru/errors/deal-already-closed",
  "title": "Invalid Deal State Transition",
  "status": 422,
  "detail": "Deal 'b2f6b8e8' is in CLOSED stage and cannot be transitioned to NEGOTIATION.",
  "instance": "/api/v1/deals/b2f6b8e8/advance-stage",
  "code": "DEAL_INVALID_STATE_TRANSITION",
  "correlation_id": "c7e2b1a0-9876-4321-fedc-ba9876543210",
  "invalid_params": []
}
```

---

## 2. Exception Hierarchy

All backend exceptions inherit from a unified base class:

```mermaid
flowchart TD
    BASE["RealtorOSError (Base Class)"]
    
    BASE --> DOM["DomainError (422 Unprocessable)"]
    BASE --> NOTFOUND["NotFoundError (404 Not Found)"]
    BASE --> CONFLICT["ConflictError (409 Conflict)"]
    BASE --> SEC["SecurityError (401 / 403)"]
    BASE --> GATE["IntegrationError (502 / 504)"]
    
    DOM --> INV["InvariantViolationError"]
    DOM --> STATE["InvalidStateTransitionError"]
    
    CONFLICT --> CONC["ConcurrencyError (Optimistic Lock)"]
    CONFLICT --> DUP["DuplicateEntityError"]
    
    SEC --> TENANT["TenantIsolationBreachError (42501)"]
    SEC --> PERM["PermissionDeniedError"]
```

### Exception Code Example:
```python
class RealtorOSError(Exception):
    """Base exception for all REALTOROS application errors."""
    def __init__(self, message: str, code: str, status_code: int = 500, details: dict = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}

class InvariantViolationError(RealtorOSError):
    def __init__(self, message: str, code: str = "INVARIANT_VIOLATION"):
        super().__init__(message=message, code=code, status_code=422)

class ConcurrencyError(RealtorOSError):
    def __init__(self, message: str = "Resource was modified by another transaction"):
        super().__init__(message=message, code="OPTIMISTIC_LOCK_CONFLICT", status_code=409)
```

---

## 3. Idempotency Architecture (`X-Idempotency-Key`)

To guarantee safety across network retries for mutating operations (payments, deal state transitions, document generation):
1. **Idempotency Key Header:** Clients pass `X-Idempotency-Key: <UUID>` on mutating POST / PUT endpoints.
2. **Storage Key Composite:** Idempotency records are partitioned by:
   `Key = Hash(tenant_id, user_id, idempotency_key, request_path, sha256(request_body))`
3. **Execution Lifecycle:**

```mermaid
sequenceDiagram
    autonumber
    Client->>Middleware: POST /api/v1/payments (X-Idempotency-Key: k1)
    Middleware->>Store: Check Key Status
    
    alt Key Not Found
        Middleware->>Store: Set Status = 'PROCESSING' (TTL: 120s)
        Middleware->>Handler: Execute Payment Command
        Handler-->>Middleware: 201 Created (PaymentDTO)
        Middleware->>Store: Update Status = 'COMPLETED', Response = 201 (TTL: 24h)
        Middleware-->>Client: 201 Created
    else Key Found & Status == 'PROCESSING'
        Middleware-->>Client: 409 Conflict (Concurrent Request In Flight)
    else Key Found & Status == 'COMPLETED'
        Middleware-->>Client: 201 Created (Cached Response, Header: X-Cache: IDEMPOTENT-HIT)
    end
```

### 3.1 Idempotency Rules
- **Safe Retries:** A network disconnect during a payment will NOT create duplicate charges when the client retries with the same `X-Idempotency-Key`.
- **Payload Hash Mismatch:** If the same key is reused with a different request payload, the middleware raises `422 Unprocessable (IDEMPOTENCY_PAYLOAD_MISMATCH)`.
- **TTL Expiration:** Cached responses are retained for 24 hours.
