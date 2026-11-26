# A03 — Platform Boundaries & System Context

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A03  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. Platform Scope

REALTOROS is a **unified intelligent operating platform for real estate business operations**. The platform owns the complete business-operation surface for its users: identity & access, organizations & teams, CRM & relationships, property & listing management, deal & transaction lifecycle, document management & intelligence, financial accounting, Russian tax & regulatory support, business process automation, AI agents & operations, knowledge management, analytics & reporting, risk detection & compliance, communications & notifications, tasks/activities/calendar, and platform administration.

The platform deliberately does **not** own external services: legal representation, banking/money movement, state registry (Rosreestr) direct access, notary services, listing portal operation, or brokerage-as-a-service. These are accessed through defined integration boundaries.

---

## 2. Internal Platform Capabilities

| Capability Group | Responsibilities Owned by REALTOROS |
|------------------|-------------------------------------|
| Identity, Accounts & Access | User authentication, authorization, roles, permissions, sessions, MFA |
| Organizations, Agencies & Teams | Organization lifecycle, team lifecycle, membership, invitations, delegation |
| CRM & Relationship Management | Clients, counterparties, relationships, interactions, relationship history |
| Property & Listing Management | Property records, cadastral data, listings, property matching |
| Deal & Transaction Management | Deal lifecycle, stages, negotiation, coordination, completion |
| Document Management | Document intake, storage, versioning, lifecycle, promotion |
| Document Intelligence & OCR | OCR processing, classification, extraction, verification, ДКП normalization |
| Financial Accounting | Ledger, posting rules, financial intent, tenant-level accounting |
| Russian Tax & Regulatory | Tax regimes, regulatory checks, reporting, compliance |
| Business Process Management | Process definitions, workflow templates, automation |
| Workflow Automation | Trigger-based automation, task creation, escalation |
| AI Agents & AI Operations | AI agents, tools, autonomy levels, human approval, audit |
| Knowledge Management | Knowledge base, retrieval, grounding, graph |
| Analytics & Reporting | Dashboards, metrics, exports, management transparency |
| Risk Detection & Compliance | Risk scoring, compliance checking, audit |
| Communications & Notifications | In-platform messaging, notifications, email/integration channels |
| Tasks, Activities & Calendar | Task lifecycle, activities, calendar, reminders |
| External Integrations | Integration framework, adapters, event publishing/subscribing |
| Platform Administration & Governance | Tenant management, audit trail, admin oversight, feature flags |

---

## 3. External Actors

| Actor | Role | Interaction Mode | Trust Level |
|-------|------|------------------|-------------|
| Platform user (authenticated) | Real estate professional, agent, broker, manager | Platform UI / API | Authenticated, authorized |
| Client / counterparty | Buyer, seller, landlord, tenant | Controled client portal | Authenticated, scoped to own data |
| External service provider | Notary, bank, inspector, courier | Integration API / event | Integration-scoped, contract-bound |
| Listing portal | Property publication destination | Outbound integration | Untrusted (data out) |
| Bank / payment provider | Money movement, escrow | Inbound/outbound integration | Medium (financial) |
| Rosreestr / state registry | Property & ownership data | Inbound integration (data feed) | Medium (official) |
| Notary | Document notarization | Outbound integration | Medium (legal) |
| LLM provider (Qwen2.5-32B, localhost:8002) | AI inference | Internal service call | Platform-trusted |
| OCRNode (Tesseract 5, CPU-only) | OCR processing | Internal service call | Platform-trusted |

---

## 4. External Systems & Integration Boundaries

| External System | Integration Type | Data Direction | Responsibility | Trust Boundary |
|-----------------|------------------|----------------|----------------|----------------|
| LLM provider (llama.cpp server, localhost:8002) | Internal API call | Out (prompts) / In (responses) | Platform owns AI logic; provider owns inference | Platform-internal |
| OCRNode (Tesseract 5) | Internal service call | Out (documents) / In (OCR text) | Platform owns OCR pipeline; node owns text extraction | Platform-internal |
| Bank / payment provider | API integration | Out (payment requests) / In (payment notifications) | Platform records intent; bank owns money movement | High (financial) |
| Rosreestr / state registry | Data feed / API | In (property/ownership data) | Registry owns data; platform consumes | Medium (official) |
| Notary service | API integration | Out (document submission) / In (notarized documents) | Notary owns notarization; platform tracks status | Medium (legal) |
| Listing portals | Outbound API / feed | Out (property listings) | Portal owns publication; platform owns property data | Low (data out) |
| Email / messaging providers | API integration | Out (notifications) / In (replies) | Provider owns delivery; platform owns content | Low |
| Identity provider (future SSO) | OIDC/SAML | In (auth assertions) | IdP owns identity; platform trusts assertions | Medium (auth) |

---

## 5. Trust Boundaries

| Boundary | Description | Enforcement |
|----------|-------------|-------------|
| Platform ↔ User | Authenticated user session; RBAC enforced on every request | Authentication + authorization middleware |
| Platform ↔ Client portal | Client-scoped access to own deals/documents only | Row-level tenant/org scoping |
| Platform ↔ External provider | Integration-scoped API access; contract-bound | API keys, scoped permissions, audit |
| Platform ↔ Bank | Financial data exchange; payment initiation | Signed requests, reconciliation, audit trail |
| Platform ↔ Rosreestr | Official data consumption; read-only integration | Verified data source, audit of queries |
| Platform ↔ Notary | Document submission for notarization; status tracking | Document integrity, audit |
| Platform ↔ LLM | Prompts/responses; no autonomous financial/legal execution | Human approval gate, AI audit log |
| Tenant ↔ Tenant | Complete data isolation; no cross-tenant access | Database row-level security, application authorization |

---

## 6. Responsibilities Owned vs Delegated

| Responsibility | Owned by REALTOROS | Delegated to External Provider | Notes |
|----------------|-------------------|-------------------------------|-------|
| User authentication & authorization | ✓ | | |
| Organization & team management | ✓ | | |
| Client & counterparty management | ✓ | | |
| Property data management | ✓ | Rosreestr (data source) | Platform owns records; registry is source of truth for cadastral |
| Deal lifecycle | ✓ | | |
| Document intake & OCR | ✓ | OCRNode (text extraction) | Platform owns pipeline |
| Document notarization | | Notary (external) | Platform tracks status only |
| Financial accounting / ledger | ✓ | Bank (money movement) | Platform records intent; bank moves money |
| Russian tax & regulatory compliance | ✓ | | Specialist legal validation required (A09) |
| Listing publication | | Listing portals (external) | Platform owns property data |
| AI inference | | LLM provider (internal, localhost:8002) | Platform owns AI logic & approval gates |
| Knowledge management | ✓ | | |
| Analytics & reporting | ✓ | | |
| Audit trail | ✓ | | |

---

## 7. Major System Interactions

### 7.1 Document intake flow
User uploads document → OCRNode extracts text → Document Intelligence classifies/extracts → Deal/Transaction context updated → Accounting records financial intent → Audit trail records all steps → Human review if required.

### 7.2 Deal flow
Client onboarding → Property matching → Deal initiation → Negotiation → Document preparation → Legal/regulatory checks → Financial tracking → Transaction completion → Post-transaction.

### 7.3 AI flow
User request → AI agent (context from knowledge + documents) → Recommendation/preparation → Human approval (if consequential) → Execution (if authorized) → Audit log → Escalation on error.

### 7.4 Financial flow
Deal financial intent → Posting rules → Ledger entries → Tenant-level accounting → Bank integration (payment) → Reconciliation → Reporting.

### 7.5 External integration flow
Integration onboarding → Service request → External provider execution → Result/document return → Platform status update → Audit.

---

## 8. Avoid Premature Microservices Decomposition

This architecture does **not** decompose the platform into microservices at the product level. The platform is designed as a **modular monolith** with clear domain boundaries (B, Domain Architecture) that can be independently deployed later if operational needs justify it. Logical domain separation is preserved without introducing infrastructure complexity prematurely (per owner decision 3.5 — no unnecessary abstraction).

---

## 9. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-009 (Russian Legal and Regulatory Alignment), RP-010 (Unified Knowledge Base), RP-016 (Business-Domain Extensibility), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).

---

## 10. Packages Responsible

- **A (this package):** Platform scope, external actors, integration boundaries, trust boundaries (this artifact).
- **C (Database Architecture):** Tenant isolation at database level, row-level security.
- **D (Backend Architecture):** Integration adapters, API boundaries, authentication/authorization.
- **G (Security & Compliance):** Trust boundaries, tenant isolation, audit.
- **H (Infrastructure & Deployment):** Deployment topology, integration network boundaries.
- **J (Execution & Governance):** Integration partner onboarding, contract management.
