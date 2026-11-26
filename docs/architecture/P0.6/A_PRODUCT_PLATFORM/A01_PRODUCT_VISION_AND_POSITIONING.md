# A01 — Product Vision & Strategic Positioning

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A01  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. Product Mission

**Confirmed owner decision (binding, 3.4):** REALTOROS is a **unified intelligent operating platform for real estate business operations** serving the Russian real estate market.

Mission: To operate as the central intelligent operating system through which real estate professionals, agencies, teams, and organizations conduct their entire business — from client relationship and property management to transaction coordination, document intelligence, financial accounting, regulatory compliance, and performance management — under a single platform with hybrid AI autonomy and human accountability.

---

## 2. Product Vision

To be the intelligent operating backbone of the Russian real estate ecosystem — the platform that real estate professionals, teams, and agencies rely on to run every aspect of their business, with AI handling authorized routine work autonomously and humans retaining control over every consequential decision.

---

## 3. Core Value Proposition

| Dimension | Proposition |
|-----------|-------------|
| **Unification** | One platform for CRM, property management, deal lifecycle, document intelligence, accounting, regulatory compliance, knowledge, analytics, and AI operations — replacing fragmented point tools. |
| **Russian market alignment** | Native support for Russian real estate law, tax regimes, Rosreestr processes, document standards (ДКП/contracts), and regulatory reporting (RP-009). |
| **Hybrid AI autonomy** | AI autonomously executes authorized low-risk, repeatable operations; sensitive, legal, financial, and externally consequential actions require human authorization with full auditability (RP-012, RP-013). |
| **Multi-level audience** | Serves independent realtors, teams, agencies of any size, agency management, clients, counterparties, and external service providers through controlled interfaces (RP-002). |
| **Data isolation & sharing** | Tenant and organization isolation with authorized cross-organization sharing and collaboration (RP-017). |

---

## 4. Problems Solved

1. **Fragmented tooling:** Real estate businesses operate across disconnected CRMs, listing portals, document archives, accounting software, and messengers. REALTOROS unifies these into one operating platform.
2. **Manual document processing:** OCR and document intelligence (ДКП/contracts, acts, extracts) are manual and error-prone. REALTOROS automates intake, classification, verification, and promotion (RP-007).
3. **Transaction complexity:** Deal coordination across clients, counterparties, documents, and finances lacks a structured lifecycle with risk detection (RP-006, RP-011).
4. **Russian regulatory burden:** Tax regimes, reporting, and compliance checks are managed outside the business system. REALTOROS embeds Russian tax and regulatory support (RP-008, RP-009).
5. **AI without accountability:** AI tools operate as black boxes without attribution, permissions, or human approval gates. REALTOROS governs every consequential AI action (RP-012, RP-013).
6. **No multi-organization model:** Professionals often work across agencies/teams; most platforms assume one organization per user. REALTOROS supports multiple memberships and cross-organization collaboration (RP-002, RP-004).

---

## 5. Target Business Outcomes

- **For independent realtors:** Complete business operation in one platform — clients, properties, deals, documents, accounting, compliance — with AI assistance on routine tasks.
- **For teams & agencies:** Unified multi-user collaboration with role-based access, team workspaces, shared knowledge, and management transparency (RP-015).
- **For agency owners & management:** Cross-team visibility, performance analytics, financial controls, audit trails, and regulatory compliance oversight.
- **For clients & counterparties:** Controlled, permissioned interfaces for document review, deal status, and communication.
- **For external service providers:** Defined integration boundaries for notaries, banks, Rosreestr integrations, and other third parties.

---

## 6. Differentiation

| Factor | REALTOROS Positioning |
|--------|----------------------|
| Not a CRM only | CRM is one domain within a unified operating platform (RP-001). |
| Not a listing catalog | Listings are property data within transaction context, not the product (RP-005). |
| Not a deal tracker | Deal management includes document intelligence, accounting, and regulatory checks (RP-006, RP-007, RP-008). |
| Not a document archive | Documents are intelligent assets with OCR, classification, verification, and lifecycle (RP-007). |
| Not a chatbot | AI is an integrated platform capability with defined autonomy levels and human approval (RP-012, RP-013). |
| Not an AI wrapper | AI operates on the platform's unified data model with access to knowledge, documents, and workflows (RP-003, RP-010). |

---

## 7. Product Boundaries

### In Scope (Platform)
- Identity, accounts, access, organizations, teams, membership (A02, A04)
- CRM & relationship management (A05)
- Clients & counterparties (A05)
- Property & listing management (A05)
- Deal & transaction lifecycle management (A05, A06)
- Document management & intelligence / OCR (A05, A06)
- Financial accounting (A05)
- Russian tax & regulatory support (A05)
- Business process management & workflow automation (A05)
- AI agents & AI operations with human approval gates (A07)
- Knowledge management (A05)
- Analytics & reporting (A05)
- Risk detection & compliance (A05)
- Communications & notifications (A05)
- Tasks, activities, calendar (A05)
- External integrations (A03, A05)
- Platform administration & governance (A05, A09)

### Out of Scope (Not Product, Delegated to External Providers)
- **Legal representation:** REALTOROS does not provide legal services; it supports regulatory compliance checks and document preparation (owner decision — legal conclusions require specialist validation).
- **Financial institution / banking:** REALTOROS records financial intent and accounting; actual money movement and escrow are handled by banks/external payment providers via integration boundaries.
- **Rosreestr / state registry direct access:** REALTOROS interfaces with registry data through external integrations; direct state-system access is outside platform scope.
- **Notary services:** Document notarization is performed by licensed notaries externally; REALTOROS manages document preparation and tracking.
- **Listing portal operation:** REALTOROS manages property data; publication to third-party listing portals is an integration, not a portal operated by the platform.
- **Real estate brokerage as a service:** REALTOROS is software for professionals, not a brokerage itself.

---

## 8. What REALTOROS Is and Is Not

| Is | Is Not |
|----|--------|
| Unified intelligent operating platform for real estate business | A CRM |
| Russian-market-native platform | A property listing catalog |
| Hybrid AI autonomy with human approval | A deal tracker |
| Multi-tenant, multi-organization with isolation & sharing | A document archive |
| Platform with defined integration boundaries | A chatbot |
| AI operating on unified data model with knowledge | An AI wrapper around unrelated tools |

---

## 9. Long-Term Product Direction

- **Phase 1 (target):** Unified platform core with identity, organizations, CRM, property, deal, document intelligence, accounting, Russian regulatory support, and AI agents with human approval gates.
- **Phase 2:** Extended AI autonomy within granted policies, advanced workflow automation, cross-organization collaboration, expanded external integrations (notaries, banks, Rosreestr).
- **Phase 3:** Ecosystem extensibility — third-party plugins/integrations, marketplace of services, open platform APIs for external service providers.

International expansion is **not** a current requirement (owner decision 3.1).

---

## 10. Confirmed Owner Decisions vs Architectural Recommendations

| Item | Classification | Source |
|------|----------------|--------|
| Russian real estate market focus | Confirmed owner decision | 3.1 |
| Broad real estate ecosystem audience | Confirmed owner decision | 3.2 |
| Hybrid AI autonomy model | Confirmed owner decision | 3.3 |
| Unified operating platform (not CRM/catalog/etc.) | Confirmed owner decision | 3.4 |
| Clean target-state (no legacy preservation) | Confirmed owner decision | 3.5 |
| Long-term Phase 2/3 direction | Architectural recommendation | A01 |
| Specific integration partners (notaries, banks, Rosreestr) | Architectural recommendation | A03 |

---

## 11. Principles Addressed

RP-001 (Unified Platform), RP-002 (Multi-level Market Audience), RP-003 (Unified Data Model), RP-004 (Relationship Management), RP-005 (Property Management), RP-006 (Transaction Lifecycle Management), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-009 (Russian Legal and Regulatory Alignment), RP-010 (Unified Knowledge Base), RP-011 (Intelligent Analysis and Risk Detection), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-014 (Business Process Automation), RP-015 (Management Transparency), RP-016 (Business-Domain Extensibility), RP-017 (Security and Tenant Isolation), RP-018 (End-to-End Implementation Traceability).

---

## 12. Packages Responsible

- **A (this package):** Product vision, positioning, boundaries, differentiation (this artifact).
- **B (Domain Architecture):** Domain model realizing the value proposition.
- **J (Execution & Governance):** Roadmap and phased delivery of long-term direction.
