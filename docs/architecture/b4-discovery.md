---
status: Draft
date: 2026-07-31
author: Hermes Agent (B4 Phase 0)
version: 1.0.0
context: Architecture Freeze v2 → B4 Phase 0 Discovery
base_commit: current (post-B3)
parent: docs/architecture/architecture-freeze-v2.md
---

# B4 Phase 0 — API Architecture Discovery

> Код не пишем. Inventory, bypass audit, application service design.

---

## 1. API Inventory — All FastAPI Routes

### 1.1 Route Registry (backend/api/router.py)

| # | Prefix | Router Module | Data Access | Status |
|---|--------|--------------|-------------|--------|
| 1 | `/api/v1/clients` | `backend/api/clients.py` | **asyncpg RAW** | BYPASS |
| 2 | `/api/v1/properties` | `backend/api/properties.py` | **asyncpg RAW** | BYPASS |
| 3 | `/api/v1/deals` | `backend/api/deals.py` | **mixed** — GET via asyncpg, PATCH via SQLAlchemy+DealLifecycleService | BYPASS (GET) |
| 4 | `/api/v1/users` | `backend/api/users.py` | SQLAlchemy + UserService | ✅ Domain |
| 5 | `/api/v1/leads` | `backend/api/routes/leads.py` | SQLAlchemy + LeadService | ✅ Domain |
| 6 | `/api/v1/tasks` | `backend/api/routes/tasks.py` | SQLAlchemy + TaskService | ✅ Domain |
| 7 | `/api/v1/documents` | `backend/api/routes/documents.py` | Sync **psycopg2** via DocumentRepository | BYPASS |
| 8 | `/api/v1/notifications` | `backend/api/routes/notifications.py` | SQLAlchemy + NotificationService | ✅ Domain |
| 9 | `/api/v1/jobs` | `backend/api/routes/system_jobs.py` | SQLAlchemy + SystemJobService | ✅ Domain |
| 10 | `/api/v1/knowledge` | `backend/api/routes/knowledge.py` | SQLAlchemy + KnowledgeSearchService | ✅ Domain |
| 11 | `/api/v1/knowledge/*` | `knowledge_explorer.py` | **psycopg2 RAW** (consistency/trust/governance/traversal) | BYPASS |
| 12 | `/api/v1/platform` | `routes/platform_settings.py` | SQLAlchemy + DomainConfig | ✅ Domain |
| 13 | `/api/v1/auth` | `routes/auth.py` | **asyncpg RAW** | BYPASS |
| 14 | `/api/v1/companies` | `routes/companies.py` | **asyncpg RAW** (via get_pool) | BYPASS |
| 15 | `/api/v1/upload` | `routes/uploads.py` | **asyncpg RAW** (via get_pool) | BYPASS |
| 16 | `/api/v1/obligations` | `routes/obligations.py` | **asyncpg RAW** (via get_pool) | BYPASS |
| 17 | `/api/v1/processing` | `routes/processing.py` | Sync via DocumentRepository + PipelineRepository | BYPASS |
| 18 | `/api/v1/documents/{id}/promote-to-deal` | `routes/promote_to_deal.py` | **asyncpg RAW pool** + psycopg2 (Outbox) | BYPASS |
| 19 | `/api/v1/documents/{id}/resolve` | `routes/deal_resolution.py` | **asyncpg RAW pool** | BYPASS |
| 20 | `/api/v1/admin/events` | `routes/admin_events.py` | OutboxRepository (psycopg2) | BYPASS |
| 21 | `/api/v1/accounting` | `routes/accounting.py` | AccountingRepository (psycopg2) + DIRECT psycopg2 | HYBRID |
| 22 | `/api/v1/ledger/*` | `accounting/ledger/api/` | Repository-based | ✅ Domain |
| 23 | `/api/v1/tax/*` | `accounting/tax/api/` | Repository-based | ✅ Domain |
| 24 | `/api/v1/reports/*` | `accounting/report/` | Repository-based | ✅ Domain |
| 25 | `/api/v1/reconciliation/*` | `accounting/reconciliation/` | Repository-based | ✅ Domain |
| 26 | `/api/v1/control/*` | `accounting/control/` | Repository-based | ✅ Domain |
| 27 | `/api/v1/deals/{id}/workflow` | `routes/sprint5.py` | SQLAlchemy (stubs, no business logic) | ✅ Domain |
| 28 | `/api/v1/regulations` | `routes/sprint6a.py` | SQLAlchemy (stubs) | ✅ Domain |
| 29 | `/api/v1/analytics` | `routes/sprint7a.py` | SQLAlchemy (stubs) | ✅ Domain |
| 30 | `/api/v1/autonomous` | `routes/sprint8.py` | SQLAlchemy (stubs) | ✅ Domain |

### 1.2 Data Access Pattern Summary

```
                SQLAlchemy+Service │ ██████████ 12 modules (40%)
                asyncpg RAW        │ ██████████  5 modules (17%)
                asyncpg via pool   │ ██████      3 modules (10%)
                psycopg2 RAW       │ ██████      4 modules (13%)
                psycopg2 via Repo  │ ████        3 modules (10%)
                Mixed              │ ███         3 modules (10%)
```

---

## 2. Bypass Audit

### 2.1 Direct asyncpg (no service layer, no repository)

Все найденные вхождения **в production API-коде**, исключая test-файлы.

#### 2.1.1 `backend/api/clients.py` — **FULL BYPASS**
```
Line 1:  """Clients API — direct asyncpg (bypasses SQLAlchemy session issues)."""
Line 14: DSN = os.getenv("DATABASE_URL", ...)
Line 33: conn = await asyncpg.connect(DSN)          # list_clients
Line 36: rows = await conn.fetch("SELECT ... FROM clients ...")
Line 63: conn = await asyncpg.connect(DSN)          # get_client
Line 65: r = await conn.fetchrow("SELECT ... FROM clients WHERE id=$1 ...")
```
- **Таблица:** `public.clients`
- **Обходит:** SQLAlchemy, ClientService (отсутствует), Domain Service
- **Причина в коде:** "bypasses SQLAlchemy session issues"
- **Severity:** 🔴 HIGH — raw SQL для CRUD

#### 2.1.2 `backend/api/properties.py` — **FULL BYPASS**
```
Line 1:  """Properties API — direct asyncpg (bypasses SQLAlchemy session issues)."""
Line 14: DSN = os.getenv("DATABASE_URL", ...)
Line 47: conn = await asyncpg.connect(DSN)          # list_properties
Line 50: rows = await conn.fetch("SELECT * FROM properties ...")
Line 63: rows = await conn.fetch("SELECT * FROM properties WHERE ... ILIKE ...")  # search
Line 77: r = await conn.fetchrow("SELECT * FROM properties WHERE id=$1 ...")      # get
```
- **Таблица:** `public.properties`
- **Обходит:** SQLAlchemy, PropertyService (отсутствует)
- **Severity:** 🔴 HIGH

#### 2.1.3 `backend/api/deals.py` — **PARTIAL BYPASS**
```
Line 1:  """Deals API — direct asyncpg (bypasses SQLAlchemy session issues)."""
Line 55: conn = await asyncpg.connect(DSN)          # list_deals — BYPASS
Line 58: rows = await conn.fetch("SELECT * FROM deals ...")
Line 69: conn = await asyncpg.connect(DSN)          # get_deal — BYPASS
Line 71: r = await conn.fetchrow("SELECT * FROM deals WHERE id=$1 ...")

Line 145: deal = await session.get(Deal, deal_id)   # PATCH status — ✅ Domain
Line 149: lifecycle = DealLifecycleService(session)   # Uses service
```
- **GET endpoints** — asyncpg RAW (BYPASS)
- **PATCH /{id}/status** — SQLAlchemy + DealLifecycleService + ComplianceService (✅ Clean, ADR-042)
- **Severity:** 🟡 MEDIUM — GET bypass, PATCH clean

#### 2.1.4 `backend/api/routes/auth.py` — **FULL BYPASS**
```
Line 1:  """Auth router — JWT login with direct asyncpg ..."""
Line 28: conn = await asyncpg.connect(DSN)
Line 30: row = await conn.fetchrow("SELECT ... FROM users WHERE email=$1 AND password_hash=$2 ...")
```
- **Таблица:** `public.users`
- **Обходит:** UserService (существует!), SQLAlchemy
- **Severity:** 🔴 HIGH — обходит существующий UserService

#### 2.1.5 `backend/api/routes/promote_to_deal.py` — **FULL BYPASS** (самый сложный)
```
Line 22: import asyncpg
Line 36: DSN = os.getenv("DATABASE_URL", ...)
Line 143: async def get_pool() -> asyncpg.Pool       # creates pool
Line 249: pool = await get_pool()
Line 251: async with pool.acquire() as conn:
Line 252: intake = await conn.fetchrow("SELECT ... FROM accounting.document_intake ...")
Line 263: checksum = await conn.fetchval("SELECT checksum FROM document_intake ...")
Line 278: existing = await conn.fetchrow("SELECT ... FROM public.deals WHERE id = $1")
Line 351: await conn.execute("INSERT INTO public.deals ...")
Line 362: await conn.execute("UPDATE accounting.document_intake SET promoted_deal_id=...")
Line 426: await conn.execute("INSERT INTO public.documents ...")
Line 441: await conn.execute("INSERT INTO deal_document_packages ...")
Line 450: reqs = await conn.fetch("SELECT ... FROM document_requirements ...")
Line 471: await conn.execute("INSERT INTO deal_document_packages ...")
Line 487: await DealEventService.emit(conn, ...)      # writes to deal_timeline_events
```
- **Пишет в:** `public.deals`, `public.documents`, `accounting.document_intake`, `deal_document_packages`, `deal_timeline_events`, `compliance.organization_profiles`
- **Читает:** `accounting.document_intake`, `public.document_intake`, `document_requirements`
- **Обходит:** DealService, DealLifecycleService, DocumentRepository, Workflow Services
- **Нарушает инварианты:** I1 (пишет deal.status='initiated' минуя DealLifecycleService)
- **Severity:** 🔴🔴 CRITICAL — самая большая bypass-операция в системе

#### 2.1.6 `backend/api/routes/companies.py` — **FULL BYPASS**
```
Line 15: from backend.accounting.db.pool import get_pool
Line 23: pool = await get_pool()
Line 24: async with pool.acquire() as conn:
Line 26: await conn.execute("CREATE TABLE IF NOT EXISTS public.companies ...")  # DDL!
Line 50: rows = await conn.fetch("SELECT * FROM public.companies ...")
Line 86: await conn.execute("INSERT INTO public.companies ...")
Line 110: existing = await conn.fetchval("SELECT id FROM accounting.tax_regime ...")
Line 114: await conn.execute("INSERT INTO accounting.tax_regime ...")
Line 145: await conn.execute("UPDATE public.companies SET ...")
Line 164: await conn.execute("UPDATE accounting.tax_regime SET ...")
```
- **DDL в endpoint!** — `CREATE TABLE IF NOT EXISTS` при каждом GET /companies
- **Severity:** 🔴 CRITICAL — DDL в runtime, нет OrganizationService

#### 2.1.7 `backend/api/routes/uploads.py` — **FULL BYPASS**
```
Line 25: from backend.accounting.db.pool import get_pool
Line 182: pool = await get_pool()
Line 183: async with pool.acquire() as conn:
Line 205: await conn.execute("INSERT INTO accounting.document_intake ...")
```
- **Severity:** 🔴 HIGH

#### 2.1.8 `backend/api/routes/obligations.py` — **FULL BYPASS**
```
Line 15: from backend.accounting.db.pool import get_pool
Line 38: pool = await get_pool()
Line 40: await conn.execute("CREATE TABLE IF NOT EXISTS public.obligations ...")  # DDL!
Line 108: rows = await conn.fetch("SELECT o.*, c.name ... FROM public.obligations ...")
Line 122: await conn.fetchrow("INSERT INTO public.obligations ...")
Line 166: await conn.fetchrow("UPDATE public.obligations SET ...")
Line 203: await conn.execute("DELETE FROM public.obligations ...")
```
- **DDL в endpoint!**
- **Severity:** 🔴 CRITICAL — DDL в runtime, нет ObligationService

### 2.2 Direct psycopg2 (sync DB)

#### 2.2.1 `backend/api/routes/documents.py` — **HYBRID**
```
Line 46: return DocumentRepository(dsn=settings.DATABASE_SYNC_URL)  # via repo
Line 175: conn = repo._connect()      # DIRECT psycopg2 bypassing repo for list
Line 177: cur.execute("SELECT * FROM document_intake ...")
Line 245: conn = repo._connect()      # DIRECT for mark-ready transaction
Line 247: repo.save(doc, conn=conn)
Line 248: outbox_repo.enqueue(integration_event, conn=conn)
```
- **Severity:** 🟡 MEDIUM — частично использует DocumentRepository, но обходит его для list и транзакций

#### 2.2.2 `backend/api/routes/processing.py` — **REPOSITORY-BASED** (cleaner)
```
Line 37: return PipelineOrchestrator(settings.DATABASE_SYNC_URL)
Line 42: return DocumentRepository(settings.DATABASE_SYNC_URL)
```
- ✅ Использует репозитории и сервисы
- ⚠️ Но сами репозитории — psycopg2-based, не SQLAlchemy

#### 2.2.3 `backend/api/routes/accounting.py` — **HYBRID**
```
Line 49: return AccountingRepository(settings.DATABASE_SYNC_URL)   # via repo
Line 185: import psycopg2, psycopg2.extras                        # DIRECT bypass
Line 186: conn = psycopg2.connect(settings.DATABASE_SYNC_URL)
```
- **Severity:** 🟡 MEDIUM — AccountingRepository для core, прямые psycopg2 для queries

#### 2.2.4 Knowledge explorer routes — **DIRECT psycopg2**
```
knowledge_consistency.py:59  conn = psycopg2.connect(settings.DATABASE_SYNC_URL)
knowledge_trust.py:56        conn = psycopg2.connect(settings.DATABASE_SYNC_URL)
knowledge_governance.py      conn = psycopg2.connect(settings.DATABASE_SYNC_URL)
knowledge_traversal.py       conn = psycopg2.connect(settings.DATABASE_SYNC_URL)
knowledge_explorer.py        conn = psycopg2.connect(settings.DATABASE_SYNC_URL)
```
- **Severity:** 🟡 MEDIUM — knowledge routes bypass service layer

#### 2.2.5 `backend/api/routes/promote_to_deal.py` — **DUAL BYPASS**
```
Line 216: from backend.repositories.outbox_repository import OutboxRepository
Line 240: outbox_repo = OutboxRepository(settings.DATABASE_SYNC_URL)  # psycopg2
Line 241: outbox_repo.enqueue(integration_event)
```
- Использует и asyncpg, и psycopg2 в одном endpoint
- **Severity:** 🔴 CRITICAL

### 2.3 Bypass Summary

```
┌──────────────────────────────────────────────┬──────────┬──────────────────────────────────────┐
│ File                                         │ Pattern  │ Severity                              │
├──────────────────────────────────────────────┼──────────┼──────────────────────────────────────┤
│ api/clients.py                               │ asyncpg  │ 🔴 HIGH — полный CRUD bypass         │
│ api/properties.py                            │ asyncpg  │ 🔴 HIGH — полный CRUD bypass         │
│ api/deals.py (GET)                           │ asyncpg  │ 🟡 MEDIUM — GET bypass               │
│ routes/auth.py                               │ asyncpg  │ 🔴 HIGH — bypass UserService         │
│ routes/promote_to_deal.py                    │ asyncpg  │ 🔴🔴 CRITICAL — 7 таблиц, нарушает I1 │
│ routes/deal_resolution.py                    │ asyncpg  │ 🔴 HIGH — read-only, но bypass       │
│ routes/companies.py                          │ asyncpg  │ 🔴🔴 CRITICAL — DDL в runtime         │
│ routes/uploads.py                            │ asyncpg  │ 🔴 HIGH                              │
│ routes/obligations.py                        │ asyncpg  │ 🔴🔴 CRITICAL — DDL в runtime         │
│ routes/documents.py (list)                   │ psycopg2 │ 🟡 MEDIUM — bypass repo для list      │
│ routes/accounting.py (queries)               │ psycopg2 │ 🟡 MEDIUM — bypass repo для queries  │
│ routes/knowledge_*.py                        │ psycopg2 │ 🟡 MEDIUM — 5 knowledge files        │
│ routes/admin_events.py                       │ psycopg2 │ ⚪ LOW — использует OutboxRepository │
└──────────────────────────────────────────────┴──────────┴──────────────────────────────────────┘
```

### 2.4 Freeze v2 Invariant Violations

| Invariant | Status | Нарушитель |
|-----------|:------:|------------|
| I1: DealLifecycleService — sole writer `deal.status` | ⚠️ VIOLATED | `promote_to_deal.py:355` — INSERT `status='initiated'` |
| I2: DealLifecycleService — sole writer `deal.lifecycle_stage` | ⚠️ VIOLATED | `promote_to_deal.py:355` — INSERT `lifecycle_stage='deal_candidate'` |
| I3: `public.document_intake` — canonical source | ⚠️ RISK | `promote_to_deal.py` пишет accounting.document_intake, потом сверяет с public |
| I7: CheckpointService — delegates transitions | ⚠️ BYPASSED | `promote_to_deal.py:441` — пишет deal_document_packages напрямую |
| I10: Transactional Outbox — единственный путь | 🟡 PARTIAL | promote_to_deal emits OUTSIDE asyncpg transaction |

---

## 3. Application Services Design

### 3.1 Existing Domain Services (from Architecture Freeze v2)

```
backend/services/
├── deal_lifecycle_service.py    ← sole writer deal.status/lifecycle_stage (I1, I2)
├── deal_service.py              ← Deal CRUD, delegates transitions
├── compliance_service.py        ← pre-transition gate (I8)
├── checkpoint_service.py        ← deal_checkpoints (I7)
├── sla_service.py               ← SLA tracking (I9)
├── playbook_service.py          ← read-only workflow definitions (I6)
├── closing_workflow_service.py  ← closing ops (I11)
├── registration_workflow_service.py ← registration ops (I11)
├── mortgage_workflow_service.py ← mortgage ops (I11)
├── document_lifecycle.py        ← Document, DocumentRepository, mark_document_ready (I3)
├── deal_context_resolution/
│   └── application_service.py   ← DealApplicationService (ADR-006)
├── accounting/
│   └── repository.py            ← AccountingRepository
├── knowledge_runtime/
│   └── service.py               ← KnowledgeRuntimeService
├── lead_service.py              ← Lead CRUD + lifecycle
├── user.py                      ← UserService
├── notification_service.py      ← NotificationService
├── system_job_service.py        ← SystemJobService
├── task_service.py              ← TaskService
└── routing/                     ← RoutingService
```

### 3.2 Application Services to Create (B4 Phase 1-2)

#### 3.2.1 `DealApplicationService` (расширение)

**Файл:** `backend/services/deal_application_service.py`

**Задача:** Консолидировать все мутации Deal из promote_to_deal.py, companies.py, obligations.py.

```
DealApplicationService
├── create_deal_from_document(document_id) → deal_id
│   └── Заменяет promote_to_deal.py — вся логика создания сделки
├── create_deal(deal_type, organization_id, ...) → Deal
│   └── Заменяет прямые INSERT в deals
├── bind_document_to_deal(deal_id, document_id, role) → None
│   └── Заменяет прямые INSERT в deal_document_packages
├── create_document_requirements(deal_id, deal_type) → list[Requirement]
│   └── Заменяет запросы к document_requirements + INSERT в deal_document_packages
├── emit_deal_events(deal_id, events) → None
│   └── Заменяет DealEventService.emit — через Outbox
└── get_deal(deal_id) → Deal
    └── Заменяет asyncpg.fetchrow
```

**Инварианты:**
- Все статусные мутации делегируются `DealLifecycleService.transition()`
- Всегда создаёт deal в `status='initiated'` через `DealLifecycleService`
- Всегда записывает `organization_id`
- События только через Transactional Outbox

#### 3.2.2 `OrganizationApplicationService`

**Файл:** `backend/services/organization_application_service.py`

**Задача:** Заменить прямые asyncpg-запросы к `public.companies` и `compliance.organization_profiles` из companies.py, promote_to_deal.py, obligations.py.

```
OrganizationApplicationService
├── create_organization(name, inn, tax_regime, ...) → Organization
│   └── Заменяет companies.py:POST — INSERT + CREATE TABLE
├── update_organization(org_id, fields) → Organization
│   └── Заменяет companies.py:PUT
├── get_organization(org_id) → Organization
│   └── Заменяет companies.py:GET /{id}
├── list_organizations() → list[Organization]
│   └── Заменяет companies.py:GET
├── get_or_create_organization_profile(company_id) → organization_id
│   └── Заменяет _resolve_organization_id в promote_to_deal.py
├── create_obligation(org_id, type, amount, due_date) → Obligation
│   └── Заменяет obligations.py:POST
├── list_obligations(filters) → list[Obligation]
│   └── Заменяет obligations.py:GET
├── update_obligation(obl_id, fields) → Obligation
│   └── Заменяет obligations.py:PATCH
└── delete_obligation(obl_id) → None
    └── Заменяет obligations.py:DELETE
```

**Таблицы:** `public.companies`, `compliance.organization_profiles`, `accounting.tax_regime`, `public.obligations`

**Инварианты:**
- DDL (CREATE TABLE) убирается из API слоя — миграции только через Alembic
- Organization — отдельный bounded context, не знает про Deals

#### 3.2.3 `WorkflowApplicationService`

**Файл:** `backend/services/workflow_application_service.py`

**Задача:** Заменить прямые операции с `deal_document_packages`, `deal_requirements`, `deal_timeline_events` из promote_to_deal.py.

```
WorkflowApplicationService
├── create_requirements_for_deal(deal_id, deal_type) → list[Requirement]
│   └── Создаёт requirements + пустые deal_document_packages
├── attach_document_to_requirement(deal_id, req_id, doc_id, role) → None
│   └── Обновляет deal_document_packages
├── fulfill_requirement(deal_id, req_id) → None
│   └── status → VERIFIED
├── add_timeline_event(deal_id, event_type, title, metadata) → None
│   └── Заменяет DealEventService.emit
└── get_requirements_matrix(deal_id) → Matrix
    └── Статус всех требований для сделки
```

**Инварианты:**
- Не пишет `deal.status` / `deal.lifecycle_stage` (делегирует DealLifecycleService)
- Все timeline events через Outbox (event sourcing)

#### 3.2.4 `DocumentApplicationService`

**Файл:** `backend/services/document_application_service.py`

**Задача:** Расширить существующий `DocumentRepository` до полноценного application service.

```
DocumentApplicationService
├── upload_document(file, organization_id) → Document
│   └── Заменяет documents.py:POST /upload
├── list_documents(filters) → list[Document]
│   └── Заменяет documents.py:GET /list (убирает прямой psycopg2)
├── get_document(doc_id) → Document
│   └── Заменяет documents.py:GET /{id}
├── transition_document(doc_id, target_status) → Document
│   └── Заменяет documents.py:POST /{id}/transition
├── mark_document_ready(doc_id, actor_id) → Document, DomainEvent
│   └── Заменяет documents.py:POST /mark-ready — с outbox
├── start_processing(doc_id) → Pipeline
│   └── Заменяет processing.py:POST /start
├── get_pipeline_status(pipeline_id) → Pipeline
│   └── Заменяет processing.py:GET /{id}
└── resolve_document(doc_id) → ResolutionResult
    └── Заменяет deal_resolution.py:POST /resolve
```

---

## 4. API Ownership Matrix

| Route Prefix | Owner Module | Current Bypass | Freeze Compliant | Target Service |
|---|---|---|---|---|
| `/api/v1/clients` | `api/clients.py` | 🔴 asyncpg RAW | ❌ | **ClientApplicationService** (new) |
| `/api/v1/properties` | `api/properties.py` | 🔴 asyncpg RAW | ❌ | **PropertyApplicationService** (new) |
| `/api/v1/deals` GET | `api/deals.py` | 🟡 asyncpg GET | ❌ | **DealApplicationService** |
| `/api/v1/deals/{id}/status` PATCH | `api/deals.py` | ✅ DealLifecycleService | ✅ | DealLifecycleService |
| `/api/v1/users` | `api/users.py` | ✅ UserService | ✅ | UserService |
| `/api/v1/leads` | `routes/leads.py` | ✅ LeadService | ✅ | LeadService |
| `/api/v1/tasks` | `routes/tasks.py` | ✅ TaskService | ✅ | TaskService |
| `/api/v1/documents` | `routes/documents.py` | 🟡 psycopg2 bypass | ❌ | **DocumentApplicationService** |
| `/api/v1/notifications` | `routes/notifications.py` | ✅ NotificationService | ✅ | NotificationService |
| `/api/v1/jobs` | `routes/system_jobs.py` | ✅ SystemJobService | ✅ | SystemJobService |
| `/api/v1/knowledge` search | `routes/knowledge.py` | ✅ KnowledgeSearchService | ✅ | KnowledgeRuntimeService |
| `/api/v1/knowledge/explorer` | `knowledge_explorer.py` | 🟡 psycopg2 RAW | ❌ | KnowledgeRuntimeService |
| `/api/v1/knowledge/consistency` | `knowledge_consistency.py` | 🟡 psycopg2 RAW | ❌ | KnowledgeRuntimeService |
| `/api/v1/knowledge/trust` | `knowledge_trust.py` | 🟡 psycopg2 RAW | ❌ | KnowledgeRuntimeService |
| `/api/v1/knowledge/governance` | `knowledge_governance.py` | 🟡 psycopg2 RAW | ❌ | KnowledgeRuntimeService |
| `/api/v1/knowledge/traversal` | `knowledge_traversal.py` | 🟡 psycopg2 RAW | ❌ | KnowledgeRuntimeService |
| `/api/v1/platform` | `routes/platform_settings.py` | ✅ DomainConfig | ✅ | DomainConfig |
| `/api/v1/auth/login` | `routes/auth.py` | 🔴 asyncpg RAW | ❌ | **UserService** (exists!) |
| `/api/v1/companies` | `routes/companies.py` | 🔴🔴 asyncpg + DDL | ❌ | **OrganizationApplicationService** |
| `/api/v1/upload` | `routes/uploads.py` | 🔴 asyncpg RAW | ❌ | **DocumentApplicationService** |
| `/api/v1/obligations` | `routes/obligations.py` | 🔴🔴 asyncpg + DDL | ❌ | **OrganizationApplicationService** |
| `/api/v1/processing` | `routes/processing.py` | 🟡 psycopg2 via repos | ❌ | **DocumentApplicationService** |
| `/api/v1/documents/{id}/promote-to-deal` | `routes/promote_to_deal.py` | 🔴🔴 asyncpg WRITES | ❌ | **DealApplicationService** |
| `/api/v1/documents/{id}/resolve` | `routes/deal_resolution.py` | 🔴 asyncpg READ | ❌ | **DocumentApplicationService** |
| `/api/v1/admin/events` | `routes/admin_events.py` | ⚪ OutboxRepository | ✅ | OutboxRepository |
| `/api/v1/accounting` | `routes/accounting.py` | 🟡 psycopg2 queries | ❌ | AccountingRepository (extend) |
| `/api/v1/deals/{id}/workflow` | `routes/sprint5.py` | ✅ SQLAlchemy stubs | ✅ | Workflow Services |
| `/api/v1/regulations` | `routes/sprint6a.py` | ✅ SQLAlchemy stubs | ✅ | RegulatoryIntelligenceService |
| `/api/v1/analytics` | `routes/sprint7a.py` | ✅ SQLAlchemy stubs | ✅ | AnalyticsService |
| `/api/v1/autonomous` | `routes/sprint8.py` | ✅ SQLAlchemy stubs | ✅ | AutonomousOperationsService |
| `/api/v1/ledge/*` | `accounting/ledge/` | ✅ Repository | ✅ | LedgerRepository |
| `/api/v1/tax/*` | `accounting/tax/` | ✅ Repository | ✅ | TaxRepository |
| `/api/v1/reports/*` | `accounting/report/` | ✅ Repository | ✅ | ReportRepository |
| `/api/v1/reconciliation/*` | `accounting/reconciliation/` | ✅ Repository | ✅ | ReconciliationRepository |
| `/api/v1/control/*` | `accounting/control/` | ✅ Repository | ✅ | ControlRepository |

### Status Summary

| Status | Count | % |
|---|---|---|
| ✅ Clean (already domain service) | 15 | 42% |
| ❌ Bypass (needs application service) | 16 | 46% |
| ⚪ Acceptable bypass (admin/repo) | 4 | 12% |

---

## 5. Recommended B4 Phase 1 Action Items

### 5.1 Priority 1 — Critical (DDL + I1 violations)

1. **Вынести DDL из API в Alembic миграции**
   - `companies.py:26` — `CREATE TABLE IF NOT EXISTS public.companies`
   - `obligations.py:40` — `CREATE TABLE IF NOT EXISTS public.obligations`
   - ⚡ Создать миграции и удалить CREATE TABLE из endpoint'ов

2. **promote_to_deal.py → DealApplicationService**
   - Перенести всю логику создания сделки в `DealApplicationService.create_deal_from_document()`
   - Статус `initiated` — через `DealLifecycleService.transition()` (I1 compliance)
   - `lifecycle_stage` — через `DealLifecycleService.transition_lifecycle()` (I2 compliance)
   - Timeline events — через Outbox

### 5.2 Priority 2 — High

3. **clients.py → ClientApplicationService**
4. **properties.py → PropertyApplicationService**
5. **auth.py → UserService (existing)**
6. **companies.py → OrganizationApplicationService**
7. **obligations.py → OrganizationApplicationService**
8. **uploads.py → DocumentApplicationService**

### 5.3 Priority 3 — Medium

9. **deals.py GET → DealApplicationService** (SQLAlchemy + Deal model)
10. **documents.py list → DocumentApplicationService** (убрать psycopg2)
11. **accounting.py queries → AccountingRepository** (extend)
12. **knowledge_*.py → KnowledgeRuntimeService**

---

## 6. Appendix: Known Anti-Patterns

### 6.1 DSN Duplication

Каждый bypass-файл дублирует DSN:
```python
DSN = os.getenv("DATABASE_URL", "postgresql+asyncpg://realtoros:realtoros15!@127.0.0.1:5432/realtoros")
DSN = DSN.replace("+asyncpg", "")
```
Встречается в 4 файлах: `clients.py`, `properties.py`, `deals.py`, `auth.py`.

**Fix:** Использовать `backend.config.settings` единообразно.

### 6.2 Mixed async/sync в одном эндпоинте

`promote_to_deal.py` использует asyncpg pool для основных операций и отдельный psycopg2 connection для Outbox — **в разных транзакциях**.

```python
async with pool.acquire() as conn:   # asyncpg — Transaction A
    await conn.execute("INSERT INTO deals ...")
    ...
_outbound_document_ready(...)        # psycopg2 — Transaction B (OUTSIDE A!)
```

Это нарушает Transactional Outbox pattern: если Transaction B fail после Transaction A, outbox-событие потеряно.

**Fix:** Application Service с единой транзакцией (через SQLAlchemy или единый psycopg2 connection).

### 6.3 Knowledge routes — отдельный connection на каждый endpoint

5 knowledge-файлов открывают `psycopg2.connect()` в каждом endpoint'е без пула:

```python
conn = psycopg2.connect(settings.DATABASE_SYNC_URL)
```

**Fix:** KnowledgeRuntimeService с единым connection management.

---

*Документ создан 2026-07-31. Версия 1.0.0.*  
*Фаза: B4 Phase 0 — Discovery.*  
*Следующий шаг: B4 Phase 1 — Application Service implementation.*
