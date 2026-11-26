# D06 — Authentication & Security Architecture

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D06  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-004`, `ADR-P0.6-D-006`

---

## 1. Authentication Engine & Identity Plane

Authentication in REALTOROS decouples global identity from tenant workspaces. A single human user holds one global account in the identity plane (`app.users`), which can hold memberships in multiple organizational or personal tenants (`app.tenant_memberships`).

### 1.1 JWT Claims Contract
Access tokens are signed using asymmetric EdDSA (or RS256) and carry strict standard claims:

```json
{
  "iss": "https://auth.realtoros.ru",
  "sub": "b2f6b8e8-6e5a-4e2a-9e1b-0e1a2b3c4d5e",       // user_id (UUID)
  "tid": "a1c5d9f0-1234-5678-9abc-def012345678",       // active tenant_id (UUID)
  "org_id": "c3e7f9a1-8765-4321-fedc-ba9876543210",    // organization_id (optional)
  "actor_type": "USER",                                 // USER | SERVICE | WORKER
  "roles": ["agency_senior_realtor", "deal_manager"],   // Active roles in tenant
  "scopes": ["deals:write", "clients:read", "docs:sign"],
  "iat": 1732296000,
  "exp": 1732303200                                    // 2-hour validity
}
```

### 1.2 Actor Taxonomy
1. **`USER`:** Interactive human users (realtors, directors, legal specialists, end clients). Always requires `user_id != NULL`.
2. **`SERVICE`:** Internal automation processes (e.g., OCR extraction worker, Knowledge Graph indexer). Requires `service_id`, `user_id = NULL`.
3. **`WORKER`:** Background infrastructure daemons (e.g., `outbox_publisher`, scheduled task runner). Operates tenant-free or as system operator.

---

## 2. Password Hashing & Secret Security

- **Password Hashing:** Passwords are never stored in plain text. In compliance with Package C (`C11_DATABASE_SECURITY_MODEL.md`), the backend utilizes **Argon2id** (`m=65536, t=3, p=4`), resistant to GPU and side-channel attacks.
- **API Secrets & Tokens at Rest:** External integration tokens (Cian API keys, bank credentials, Telegram bot tokens) are encrypted before insertion into `app.integration_credentials` using **AES-256-GCM** with tenant-derived encryption keys.
- **Zero-Trust Token Introspection:** Every incoming API call validates token signature, expiration timestamp (`exp`), and tenant validity without querying the user database on every single request.

---

## 3. Role-Based Access Control (RBAC) & Scope Matrix

Permissions are checked at the Application Service layer via declarative permission guards:

```python
from backend.platform.auth.rbac import require_permissions

class DealApplicationService:
    @require_permissions("deals:advance_stage")
    async def advance_stage(self, cmd: AdvanceDealStageCommand, ctx: TenantContext):
        ...
```

### Standard Permission Catalog

| Domain | Role | Allowed Permissions |
|---|---|---|
| **Platform** | `platform_admin` | `platform:admin`, `tenants:provision`, `audit:read_all` |
| **Organization** | `agency_director` | `org:manage`, `teams:manage`, `users:invite`, `reports:read_all` |
| **Deals (D07)** | `senior_realtor` | `deals:create`, `deals:read_own_and_team`, `deals:advance_stage` |
| **Deals (D07)** | `realtor` | `deals:create`, `deals:read_own`, `deals:update_own` |
| **Accounting (D13)**| `accountant` | `accounting:post_entry`, `accounting:view_ledger`, `tax:read` |
| **Client (D03)** | `client_counterparty`| `portal:view_own_deal`, `portal:upload_documents` |
| **AI Agents (D15)** | `ai_agent` | Limited to L0-L2 permissions; mutating ops routed to G1-G5 gates |
