# B2 — Organization Domain: Architecture Discovery

```
Program:            B — Product Layer Expansion
Stream:             B2 — Organization Domain
Status:             Architecture Discovery
Predecessors:       Epic 3 Stream 1 (Organization Profile) — proposal approved
                    Stream A (Deal Lifecycle Hardening) — partially complete
                    Stream D (Operational Readiness) — in progress
Date:               2026-07-30
```

---

## 1. Audit — Current Organization State

### 1.1 Tables / Models

| Table | Schema | PK | ORM Model? | Status |
|-------|--------|----|-----------|:------:|
| `public.companies` | public | `id` (UUID) | ❌ No — raw asyncpg only | ✅ In use |
| `accounting.tax_regime` | accounting | `id` (UUID), FK → `company_id` | ❌ No — raw asyncpg | ✅ In use |
| `compliance.organization_profiles` | compliance | `organization_id` (UUID) | ❌ **Table does not exist** | 🔴 Not created |
| `public.document_intake` | public | `document_id` (text) | ❌ No — raw psycopg2 | ✅ In use |

**Key finding:** The only organization entity that exists is `public.companies`, managed through raw asyncpg queries in `backend/api/routes/companies.py`. There is no SQLAlchemy model for it. The `compliance/` Python package does not exist — Epic 3 Stream 1 proposal is **approved but not implemented**.

### 1.2 `public.companies` — Current Structure

```sql
public.companies (
    id              UUID        PRIMARY KEY,
    name            VARCHAR(200),
    inn             VARCHAR(12),
    kpp             VARCHAR(9),
    ogrn            VARCHAR(15),
    legal_address   TEXT,
    actual_address  TEXT,
    okved           VARCHAR(20),
    bank_name       VARCHAR(200),
    bank_bik        VARCHAR(9),
    bank_account    VARCHAR(20),
    phone           VARCHAR(20),
    email           VARCHAR(100),
    ceo_name        VARCHAR(200),
    ceo_position    VARCHAR(200),
    tax_regime      VARCHAR(100),  -- free text: 'usn_income', 'usn_income+envd', etc.
    is_active       BOOLEAN,
    created_at      TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ
)
```

Additional tax regime data lives in `accounting.tax_regime` (FK → `company_id`).

**Problems identified in Epic 3 Stream 1 proposal:**
- Uses `id` as PK, not `organization_id` — incompatible with ADR-005
- Missing key Compliance fields: `entity_type`, `has_employees`, `has_vat`, `reporting_period`
- Data split across `public.companies` and `accounting.tax_regime`
- Managed in `accounting` schema context, though it's system-wide data
- No ORM model — direct asyncpg access with `CREATE TABLE IF NOT EXISTS`

### 1.3 How Organization Connects — Current Relationships

```
┌──────────────────────┐
│ public.companies     │  PK: id
│ (legal details)      │
└──────────┬───────────┘
           │ company_id (string, loose coupling — no FK)
           ▼
┌──────────────────────┐
│ accounting.          │  FK: company_id → public.companies.id (no DB constraint)
│ document_intake      │  Used during promote_to_deal to get company_id
└──────────┬───────────┘
           │ promoted_deal_id (after promotion)
           ▼
┌──────────────────────┐
│ public.document_     │  organization_id (free-text string, NOT FK)
│ intake               │  promoted_deal_id → deals.id
└──────────┬───────────┘
           │ promoted_deal_id
           ▼
┌──────────────────────┐
│ public.deals         │  ❌ NO organization_id column
│                      │  PK: id
└──────────────────────┘
```

**Critical gap:** Deal has no FK to any organization entity. The `company_id` from `accounting.document_intake` is consumed during `promote_to_deal` but never persisted on the Deal. Documents carry `organization_id` as a free-text string, not a foreign key.

### 1.4 Where `organization_id` Is Used

| Context | Location | Type | Notes |
|---------|----------|------|-------|
| Document upload | `backend/api/routes/documents.py:74,95` | Form param `organization_id: str` | Free text, no validation |
| Document lifecycle | `backend/services/document_lifecycle.py:53,152` | `organization_id: str` on `Document` dataclass | Persisted to `document_intake` |
| `document.ready` event | `document_lifecycle.py:152` | `organization_id` in payload | Flows to outbox → DCR Consumer |
| Companies API | `backend/api/routes/companies.py` | Uses `id`, not `organization_id` | Raw asyncpg, no domain model |
| Deal model | `backend/models/deal.py` | **ABSENT** | No `organization_id` column |
| `deal.status_changed` event | `deal_lifecycle_service.py:214-223` | **ABSENT** | Payload has `deal_id`, `old_status`, `new_status`, `actor`, `reason` — no `organization_id` |

**Finding:** `organization_id` flows through the Document pipeline (upload → lifecycle → document.ready event) but is **lost at the Deal boundary**. Once a document is promoted to a deal, the organization context is severed. This breaks ADR-005's mandate that all Compliance entities carry `organization_id`.

---

## 2. Target Model

### 2.1 Organization Aggregate

The Organization aggregate was designed in Epic 3 Stream 1 proposal (`docs/epics/epic3/stream-01-organization-profile/proposal.md`). This proposal is the canonical design and should be treated as the target.

#### Core Entity: `OrganizationProfile`

```python
@dataclass(frozen=True)
class OrganizationProfile:
    organization_id: UUID          # canonical ID (per ADR-005)
    name: str                      # ООО "Риэлторос" / ИП Иванов
    entity_type: EntityType        # ip | ooo | group | branch
    inn: str                       # ИНН (10 or 12 digits)
    tax_regime: TaxRegime          # usn_6 | usn_15 | osno | patent | eshn | self_employed
    has_employees: bool
    has_vat: bool
    region_code: RegionCode        # normalized region code
    reporting_period: ReportingPeriod  # monthly | quarterly | yearly
    settings: dict                 # rarely-used config (e.g., usn_rate)
    version: int = 1               # optimistic locking
    created_at: datetime
    updated_at: datetime
    created_by: str | None
    updated_by: str | None
    source: str | None
```

#### Value Objects

| Enum | Values |
|------|--------|
| `EntityType` | `ip`, `ooo`, `group`, `branch` |
| `TaxRegime` | `usn_6`, `usn_15`, `osno`, `patent`, `eshn`, `self_employed` |
| `ReportingPeriod` | `monthly`, `quarterly`, `yearly` |

#### Persistence: `compliance.organization_profiles`

- Schema: `compliance` (new Product Layer schema, NOT `public`)
- PK: `organization_id` (UUID)
- Unique constraint: `inn`
- Indexes: `name`, `region_code`
- Soft-delete via `archived_at` timestamp

### 2.2 Bounded Context — Who Owns Organization?

```
┌─────────────────────────────────────────────────────────┐
│  PLATFORM LAYER (FROZEN)                                │
│  public.companies — legal details (bank, KPP, OGRN, CEO)│
│  Remains unchanged. Compliance does not replace it.     │
└────────────────────────┬────────────────────────────────┘
                         │  initial import: organization_id = companies.id
                         ▼
┌─────────────────────────────────────────────────────────┐
│  PRODUCT LAYER — COMPLIANCE CONTEXT                     │
│  compliance.organization_profiles                       │
│  Owned by: Compliance Kernel (Epic 3)                   │
│  Package: backend/compliance/                           │
│  Contains: Compliance-significant fields only           │
│  DOES NOT contain: bank, KPP, OGRN, addresses, CEO      │
└─────────────────────────────────────────────────────────┘
```

**Ownership rules:**
- **Compliance Context** owns `OrganizationProfile` — creates, reads, updates, archives
- **Deal Context** references `organization_id` (FK) — reads OrganizationProfile via Repository interface, never mutates it
- **Document Context** carries `organization_id` — set at upload, flows through lifecycle
- **Platform Layer** (`public.companies`) — frozen, not modified by Product Layer

### 2.3 Relationships

```
Organization (compliance.organization_profiles)
  │
  ├── 1:N → Deal (deals.organization_id FK)           ← NEW (B2.2)
  ├── 1:N → Document (document_intake.organization_id) ← Exists but free-text
  ├── 1:N → User                                        ← Loose (via company membership)
  ├── 1:N → BusinessEvent (Epic 3 Stream 3)            ← Future
  ├── 1:N → Task (Epic 3 Stream 10)                    ← Future
  ├── 1:N → OrganizationOverride (Epic 3 Stream 2)     ← Future
  └── 1:N → OrganizationRelationship (ADR-022)          ← Future (B2.4)

OrganizationRelationship (ADR-022)
  ├── parent_organization_id → organization_profiles
  ├── child_organization_id → organization_profiles
  └── relationship_type: branch | subsidiary | partner | broker_agency
```

---

## 3. Gap Analysis

### 3.1 Implementation Changes (No ADR Required)

| # | Change | Complexity | Status | Epic 3 Stream 1 T# |
|---|--------|:----------:|:------:|--------------------|
| **G1** | Create `backend/compliance/` package — domain, application, infrastructure, api | Medium | 🔴 Not started | T1-T7 |
| **G2** | Create `compliance.organization_profiles` table (migration) | Low | 🔴 Not started | T4 |
| **G3** | Implement `OrganizationProfile` domain model + enums + errors | Low | 🔴 Not started | T1 |
| **G4** | Implement `IOrganizationProfileRepository` interface | Low | 🔴 Not started | T2 |
| **G5** | Implement `OrganizationService` application service | Medium | 🔴 Not started | T3 |
| **G6** | Implement SQLAlchemy repository implementation | Medium | 🔴 Not started | T4 |
| **G7** | Implement FastAPI CRUD endpoints for organizations | Medium | 🔴 Not started | T5 |
| **G8** | Add `deal.organization_id` FK → `compliance.organization_profiles` | Low | 🔴 Not started | N/A (B2.2) |
| **G9** | Backfill existing deals with default organization | Low | 🔴 Not started | N/A (B2.3) |
| **G10** | Organization search/listing API for deal creation context | Low | 🔴 Not started | N/A (B2.5) |
| **G11** | Add `organization_id` to `deal.status_changed` event payload | Low | 🔴 Not started | N/A |
| **G12** | Migration script from `public.companies` → `compliance.organization_profiles` | Medium | 🔴 Not started | T6 |
| **G13** | In-memory repository for downstream Stream testing | Low | 🔴 Not started | T7 |

**Status:** 0 of 13 implementation changes completed. The entire `compliance/` package, migration, and wiring are pending. Epic 3 Stream 1 proposal (1319 lines) is fully designed and approved; implementation plan estimates ~3.5 days.

### 3.2 Architectural Changes (ADR Required)

| # | ADR | Change | Complexity |
|---|-----|--------|:----------:|
| **A1** | **ADR-022** | Organization Relationship Model — inter-organization relationships (branch↔parent, broker↔agency), directional links, relationship types | Medium |

**ADR-022 scope (from Program B discovery):**
- Inter-organization relationship types: `branch`, `subsidiary`, `partner`, `broker_agency`
- Directional links: parent → child
- Relationship metadata: `valid_from`, `valid_to`, `is_active`
- FK constraints: `parent_organization_id`, `child_organization_id` → `organization_profiles`
- Cross-context impact: Deal context needs to validate organization hierarchy for multi-org deal scenarios

### 3.3 Gap Severity Assessment

| Gap | Severity | Why |
|-----|:--------:|-----|
| No `compliance.organization_profiles` table | 🔴 CRITICAL | Blocks all downstream Compliance streams (Streams 2-11) |
| No `organization_id` on Deal | 🔴 CRITICAL | Violates ADR-005; deals are un-scoped to organizations |
| No `organization_id` in `deal.status_changed` event | 🟡 HIGH | Consumers can't route events to correct organization context |
| `document_intake.organization_id` is free-text | 🟡 HIGH | No referential integrity; orphaned documents possible |
| `public.companies` managed via raw SQL | 🟡 MEDIUM | No domain model, no validation, no test coverage |
| Tax regime split across `companies` + `tax_regime` | 🟡 MEDIUM | Two sources of truth for tax regime |
| No organization relationship model | 🟢 LOW | Not blocking; can be added after core Organization exists |

---

## 4. Integration Points

### 4.1 Organization → Deal Lifecycle

The Organization domain integrates with the Deal lifecycle at multiple touchpoints:

```
                    DOCUMENT UPLOAD
                         │
                         │  organization_id (form param, free-text)
                         ▼
              ┌─────────────────────┐
              │  document_intake    │
              │  .organization_id   │
              │  .promoted_deal_id  │
              └──────────┬──────────┘
                         │  document.ready event
                         │  payload: { document_id, organization_id, profile, ... }
                         ▼
              ┌─────────────────────┐
              │  DCR Consumer       │
              │  Creates/updates    │
              │  Deal               │
              └──────────┬──────────┘
                         │  deal.status_changed event
                         │  payload: { deal_id, old_status, new_status, actor, reason }
                         │  ❌ NO organization_id
                         ▼
              ┌─────────────────────┐
              │  Event Outbox       │
              │  Consumers receive  │
              │  events without     │
              │  organization_id    │
              └─────────────────────┘
```

### 4.2 How `organization_id` SHOULD Flow Into `deal.status_changed`

**Current `_emit_status_changed_event` payload (deal_lifecycle_service.py:214-223):**

```python
payload={
    "deal_id": str(deal.id),
    "old_status": old_status,
    "new_status": new_status,
    "old_stage": old_stage,
    "new_stage": new_stage_val,
    "reason": reason,
    "actor": actor,
    "timestamp": datetime.now(timezone.utc).isoformat(),
}
```

**Missing:** `organization_id`

**Fix:** After G8 (add `deal.organization_id` FK), extend the event payload:

```python
payload={
    "deal_id": str(deal.id),
    "organization_id": str(deal.organization_id),  # ← NEW
    "old_status": old_status,
    "new_status": new_status,
    ...
}
```

This enables consumers to route events per-organization and enforce ADR-005 isolation.

### 4.3 Integration Checklist

| Integration Point | Current State | Target | Gap |
|-------------------|---------------|--------|-----|
| Document upload → organization | Free-text `organization_id` param | Validated FK to `organization_profiles` | G1-G7 |
| `document.ready` event | Carries `organization_id` from doc | Same — already in payload | None |
| DCR Consumer → Deal | No `organization_id` written | Set `deal.organization_id` from doc | G8 |
| `deal.status_changed` event | No `organization_id` in payload | Include `organization_id` | G11 |
| `deal.accounting_ready` event | No `organization_id` in payload | Include `organization_id` | G11 |
| Accounting Consumer | No organization scoping | Filter by `organization_id` | Future |
| Graph Sync Consumer | No organization metadata | Include in graph node metadata | Future |

### 4.4 Dependency Diagram

```
Epic 3 Stream 1 (Organization Profile)
  │  Creates compliance.organization_profiles, Repository, API
  │  BLOCKS: All Compliance streams (2-11)
  ▼
B2 — Organization Domain (THIS STREAM)
  │  Wires organization_id into Deal, events, and Product Layer
  │  BLOCKS: Multi-tenancy in Deal context
  ▼
B1 (Deal Domain) + B3 (Workflows) + B4 (APIs) + B5 (Automation)
  │  All depend on organization_id being present on Deal
  ▼
Epic 3 Streams 2-11 (Compliance Engines)
     All depend on OrganizationProfile existing
```

---

## 5. Implementation Sequence (Recommended)

### Phase 1: Foundation (Week 1-2)

```
1. Review + merge Epic 3 Stream 1 branch to master (G1-G7)
   → Creates compliance/ package, migration, API
2. Add deal.organization_id FK (G8)
3. Backfill existing deals (G9)
4. Add organization_id to deal events (G11)
```

### Phase 2: Integration (Week 2-3)

```
5. Organization search/listing API (G10)
6. Migration script from public.companies (G12)
7. ADR-022: Organization Relationship Model (A1)
```

### Phase 3: Downstream Enablement (Week 3-4)

```
8. In-memory repository for testing (G13)
9. Wire Compliance Consumers to use organization_id
10. Validate ADR-005 isolation at Deal level
```

---

## 6. Quick Wins (can be done immediately, no ADR needed)

| # | Action | Time | Unlocks |
|---|--------|:----:|---------|
| Q1 | Merge Epic 3 Stream 1 branch | 1 day | OrganizationProfile entity + API |
| Q2 | Add `deal.organization_id` nullable FK | 1 hour | Deal↔Org relationship |
| Q3 | Backfill existing deals with default org | 30 min | Data integrity |
| Q4 | Add `organization_id` to `deal.status_changed` payload | 30 min | Event routing |

---

## 7. Files Analyzed

| File | Purpose |
|------|---------|
| `docs/epics/epic3/stream-01-organization-profile/proposal.md` | Canonical OrganizationProfile design (1319 lines) |
| `docs/epics/epic3/stream-01-organization-profile/implementation.md` | Implementation plan (T1-T7, ~3.5 days) |
| `docs/epics/epic3/stream-01-organization-profile/tests.md` | Test strategy (23 tests across 4 layers) |
| `docs/adr/ADR-005-multi-organization-isolation.md` | `organization_id` as mandatory boundary |
| `docs/adr/ADR-020-deal-lifecycle.md` | Deal state machine + event emission rules |
| `docs/adr/ADR-042-deal-lifecycle-state-machine.md` | Two-tier lifecycle model |
| `docs/architecture/stream-b-discovery.md` | Program B overview (B2 section) |
| `docs/epics/epic3/STATUS.md` | Epic 3 status — architecture approved, implementation pending |
| `backend/models/deal.py` | Deal model — no `organization_id` field |
| `backend/services/deal_lifecycle_service.py` | Lifecycle state machine — events lack `organization_id` |
| `backend/services/document_lifecycle.py` | Document model — has `organization_id` as free-text string |
| `backend/api/routes/companies.py` | Companies CRUD — raw asyncpg, `id`-based |
| `backend/api/routes/promote_to_deal.py` | Deal creation — consumes `company_id`, doesn't persist to Deal |
| `backend/infrastructure/consumers/deal_context_resolution_consumer.py` | DCR Consumer — no organization context |
| `backend/core/domain_events.py` | Event types — `deal.status_changed` defined |
| `backend/migrations/versions/040_add_promoted_deal_id_to_document_intake.py` | Document→Deal bridge migration |

---

*End of B2 Organization Domain Architecture Discovery*
