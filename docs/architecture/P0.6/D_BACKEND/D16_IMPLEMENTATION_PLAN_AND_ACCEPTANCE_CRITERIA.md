# D16 — Backend Implementation Plan & Acceptance Criteria

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D16  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D Backend Architecture Implementation (D2 Roadmap)  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-003`, `ADR-P0.6-D-008`

---

## 1. Clean Target-State Implementation Strategy

In strict adherence to the Owner's mandate and `ADR-P0.6-D-003`:
1. **Zero Legacy Baggage:** The backend implementation will NOT preserve obsolete database schemas, legacy service structures, or backward-compatibility layers.
2. **Direct-to-Target Construction:** Code is built directly to the approved Package B domain model and Package C physical database contracts (reconciled 59 aggregate tables in C03 §2.3 and C10 bootstrap text).
3. **Decoupled Verification:** All implementation work is verified using pure domain unit tests, protocol fakes, and FastAPI schema contracts without live database connections or migrations.

---

## 2. Phased Implementation Sequencing (D2 Roadmap)

```mermaid
flowchart LR
    D2_1["D2.1 Platform Kernel"] --> D2_2["D2.2 Identity & Tenancy"]
    D2_2 --> D2_3["D2.3 Property & Listings"]
    D2_3 --> D2_4["D2.4 Deals & Documents"]
    D2_4 --> D2_5["D2.5 Accounting & Settlement"]
    D2_5 --> D2_6["D2.6 AI Agents & Shared"]
```

### Phase D2.1: Platform Kernel & Infrastructure Bootstrap
- **Scope:** `backend/platform/`
- **Components:**
  1. `platform/session/`: `TenantContext` (with USER vs SERVICE/WORKER validation), `TenantSessionManager` with unambiguous 4-arg and 3-arg `app.bind_session` dispatch, and deterministic 42501 error middleware.
  2. `platform/outbox/`: `outbox.outbox_events` (composite PK), `outbox.event_dedup`, `outbox.aggregate_sequences`, UnitOfWork staging, and publisher daemon.
  3. `platform/audit/`: `AuditRecorder` targeting `audit.audit_records` (quarterly partitioned) with `ck_audit_actor_attribution` and 4-layer immutability.
  4. `platform/auth/`: JWT verification (claims-only tenant resolution, zero header override), Argon2id passwords, and RBAC permission decorators.
  5. `platform/errors/`: RFC 7807 problem details exception handlers and domain error hierarchy.
  6. `platform/idempotency/`: `X-Idempotency-Key` middleware and cache adapter.
- **Acceptance Gate:** 100% unit test coverage on platform components; ST-01 through ST-05 contract test suite passing.

### Phase D2.2: Identity, Tenancy & CRM Modules
- **Scope:** `domains/identity/`, `domains/organization/`, `domains/crm/`, `domains/interaction/`
- **Components:** A-1 `User` (`public.users`), A-2 `Organization` (`app.organizations`, `app.teams`, `app.workspaces`, `app.business_ownership`), A-3 `Tenant` (`public.tenants`), A-4 `Client` (`app.clients`, `app.client_preferences`, `app.client_qualification_history`), A-5 `Counterparty`, A-6 `Relationship` aggregates, repository protocols, application use cases, and REST routers.
- **Acceptance Gate:** Multi-membership resolution verified; client preferences and qualification progression passing contract tests.

### Phase D2.3: Property Assets & Listings Modules
- **Scope:** `domains/property/`, `domains/listing/`
- **Components:** A-7 `Property` (`app.properties`, `app.listings`, `app.cadastral_references`, `app.property_rights`) aggregate, cadastral validation invariants, syndication models.
- **Acceptance Gate:** Partial unique index invariant (`WHERE deleted_at IS NULL`) verified in domain logic; listing status transitions passing unit tests.

### Phase D2.4: Deals, Workflows & Documents Modules
- **Scope:** `domains/deal/`, `domains/workflow/`, `domains/document/`, `domains/doc_intelligence/`
- **Components:** A-8 `Deal` (`app.deals`, `app.deal_parties`, `app.deal_workflow_instances`), A-16 `ProcessDefinition`, A-17 `WorkflowTemplate`, A-9 `Document` (`app.documents`, `app.document_versions`, `app.document_access_grants`), A-10 `ExtractedData` (`app.extracted_data_records`, `app.extracted_field_items`) aggregates.
- **Acceptance Gate:** Deal milestone stage progression emits outbox events; document revision hashing and hybrid extracted storage contracts verified.

### Phase D2.5: Financial Settlement, Accounting & Compliance Modules
- **Scope:** `domains/settlement/`, `domains/accounting/`, `domains/compliance/`, `domains/regulatory/`
- **Components:** A-11 `FinancialIntent` (`app.financial_intents`), A-12 `LedgerEntry` (`app.ledger_entries`, `app.posting_legs`, `app.chart_of_accounts`), A-13 `TaxRegime`, A-14 `ComplianceCheck`, A-15 `RiskScore` aggregates.
- **Acceptance Gate:** Double-entry balanced posting invariant (Debit == Credit) strictly enforced; optimistic locking on `app.chart_of_accounts` verified; AML risk scoring passing tests.

### Phase D2.6: AI Agent Runtime & Shared Platform Services
- **Scope:** `domains/ai_agents/`, `domains/communication/`, `domains/scheduling/`, `domains/integration/`, `domains/platform_admin/`
- **Components:** A-19 `AIAgent`, A-20 `AIPolicy`, A-21 `KnowledgeArticle`, A-23 `Notification`, A-24 `Task`, A-25 `IntegrationAdapter`, A-26 `FeatureFlag`, A-27 `AuditRecord` aggregates, AI Gateway autonomy interceptor with hard L-001..L-007 legal gates, and G1-G5 human approval routes.
- **Acceptance Gate:** AI tool calls successfully intercepted and held in pending state until approval; background task dispatcher verified with fakes.

---

## 3. Legacy Code Clean-Up & Retirement Register

The following legacy files are marked for retirement and replacement during Phase D2:

| Legacy File / Directory | Target State Replacement Module | Reason for Retirement |
|---|---|---|
| `backend/services/deal_service.py` | `domains/deal/application/services.py` | Replaced by DDD aggregate repository and command handlers |
| `backend/services/deal_lifecycle_service.py` | `domains/deal/domain/entities.py` | Replaced by pure domain state machine |
| `backend/services/lead_service.py` | `domains/crm/application/services.py` | Replaced by CRM Client aggregate |
| `backend/services/document_lifecycle.py` | `domains/document/application/services.py` | Replaced by Document aggregate and S3 vault |
| `backend/services/cost_tracker_service.py` | `domains/accounting/application/services.py` | Replaced by double-entry ledger |
| `backend/models/*.py` (flat models) | `domains/*/infrastructure/models.py` | Replaced by modular SQLAlchemy 2.0 models matching C03 §2.3 |
| `backend/api/routes/*.py` (flat routes) | `domains/*/api/endpoints.py` | Replaced by modular REST routers |
