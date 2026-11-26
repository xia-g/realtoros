# REALTOROS — P0.6-D2 API INVENTORY & SCHEMAS

**Package:** `pkg-backend-002`  
**Phase:** P0.6-D Backend Architecture Alignment & Implementation  
**Status:** COMPLETE & VERIFIED

---

## 1. API Architecture Overview

The REALTOROS API is built with FastAPI and Pydantic v2.
All request and response models inherit from `BaseSchema` which enforces:
- `extra = "forbid"` (rejecting unexpected fields to prevent security parameter injection).
- `from_attributes = True` (seamless mapping from aggregate objects).
- Strict typing and validation.

All errors are returned as standardized **RFC 7807 Problem Details** (`application/problem+json`).

---

## 2. API Endpoints Inventory

### 2.1 System & Observability
- **`GET /healthz`**
  - **Auth:** None (public).
  - **Status:** `200 OK`.
  - **Response:** `{"status": "healthy", "service": "realtoros-backend", "runtime": "Python 3.13.7"}`.

### 2.2 Authentication & Security (`/api/v1/auth`)
- **`POST /api/v1/auth/token`**
  - **Auth:** Public endpoint for token issuance.
  - **Request Schema:** `TokenRequest` (`tenant_id: UUID`, `user_id?: UUID`, `actor_type: str`, `service_id?: str`, `scopes: List[str]`).
  - **Response Schema:** `TokenResponse` (`access_token: str`, `token_type: "Bearer"`, `expires_in: 3600`).
  - **Security Rule:** Issues HMAC-SHA256 JWT containing mandatory `tid` claim.

### 2.3 CRM & Clients (`/api/v1/clients`)
- **`POST /api/v1/clients`**
  - **Auth:** Mandatory Bearer token with `crm:write` or `*`.
  - **Request Schema:** `CreateClientRequest` (`full_name: str`, `phone: str`, `email?: str`).
  - **Response Schema:** `ClientResponse` (`id`, `tenant_id`, `full_name`, `phone`, `email`, `status: "lead"`, `version: 1`).
  - **Status:** `201 Created`.
- **`POST /api/v1/clients/{client_id}/qualify`**
  - **Auth:** Mandatory Bearer token with `crm:write` or `*`.
  - **Request Schema:** `QualifyClientRequest` (`assigned_realtor_id: UUID`, `budget_min: float`, `budget_max: float`, `property_type: str`).
  - **Response Schema:** `ClientResponse` (`status: "active"`, `version > 1`).
  - **Status:** `200 OK`.

### 2.4 Deals & Workflows (`/api/v1/deals`)
- **`POST /api/v1/deals`**
  - **Auth:** Mandatory Bearer token with `deals:write` or `*`.
  - **Request Schema:** `CreateDealRequest` (`deal_number: str`, `agreed_price: float`, `property_id?: UUID`).
  - **Response Schema:** `DealResponse` (`id`, `tenant_id`, `deal_number`, `agreed_price`, `status: "active"`, `current_stage: "intake"`, `version: 1`).
  - **Status:** `201 Created`.
- **`POST /api/v1/deals/{deal_id}/advance-stage`**
  - **Auth:** Mandatory Bearer token with `deals:write` or `*`.
  - **Request Schema:** `AdvanceDealStageRequest` (`target_stage: str`).
  - **Response Schema:** `DealResponse` (`current_stage: target_stage`, `version > 1`).
  - **Status:** `200 OK` (or `422 Unprocessable Entity` if stage transition violates business invariants).

### 2.5 Accounting & Ledger (`/api/v1/accounting`)
- **`POST /api/v1/accounting/postings`**
  - **Auth:** Mandatory Bearer token with `accounting:write` or `*`.
  - **Request Schema:** `RecordPostingRequest` (`description: str`, `legs: List[PostingLegItem]`, `deal_id?: UUID`).
  - **Response Schema:** `PostingResponse` (`id`, `tenant_id`, `description`, `total_debit`, `total_credit`).
  - **Status:** `201 Created` (or `422 Unprocessable Entity` if debits != credits).

### 2.6 AI Orchestration & Tool Execution (`/api/v1/ai`)
- **`POST /api/v1/ai/execute-tool`**
  - **Auth:** Mandatory Bearer token.
  - **Request Schema:** `AIToolExecutionRequest` (`domain_id: str`, `tool_name: str`, `required_autonomy: str`, `arguments: Dict[str, Any]`, `required_gate?: str`).
  - **Response Schema:** `AIExecutionResponse`.
  - **Behavior:**
    - Ungated: executes and returns `status: "EXECUTED"`.
    - Human approval gate (G1-G5): suspends and returns `status: "SUSPENDED"`, with `approval_id`.
    - Gated regulatory domain (D10, D16): blocked fail-closed returning `403 Forbidden` (`LegalGateBlockedError`).
- **`POST /api/v1/ai/approvals/{approval_id}/grant`**
  - **Auth:** Mandatory Bearer token with `actor_type == "USER"`.
  - **Status:** `200 OK` (`status: "GRANTED"`).
