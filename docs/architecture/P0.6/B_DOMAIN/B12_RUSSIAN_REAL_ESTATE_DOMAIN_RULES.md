# B12 — Russian Real Estate Domain Rules

**Package:** P0.6-B — Domain Architecture  
**Artifact:** B12  
**Package ID:** pkg-domain-001  
**Phase:** P0.6-B  
**Mode:** Architecture design only — no implementation  
**Status:** APPROVED (owner-approved 2026-11-22 — Owner Decision P0.6-B)

---

## 1. Purpose

Model the domain requirements relevant to Russia. Cover:

- Property and cadastral identity
- Property rights and ownership records
- Participants in transactions
- Purchase and sale lifecycle
- Rental lifecycle where supported
- Documents and legal evidence
- Tax and accounting concepts
- Regulatory validation boundaries

**Rule:** Do not invent legal requirements. Record legal assumptions L-001–L-007 from Package A (A12) as unresolved validation dependencies. Specialist legal validation is mandatory before implementation of regulatory domains D10 and D16, but does not block unrelated domain design.

---

## 2. Property and Cadastral Identity (D5)

### 2.1 Cadastral Number

- Each property in Russia has a cadastral number (кадастровый номер) assigned by Rosreestr.
- The cadastral number is the primary property identity in REALTOROS.
- A property has exactly one cadastral reference (INV-017).
- Cadastral data is owned by D5; validated against Rosreestr via D19 (external integration).

**Attributes:**
- `cadastral_number` — unique identifier (e.g., 77:01:0001001:1234)
- `cadastral_district` — cadastral district
- `cadastral_quarter` — cadastral quarter

**Legal assumption:** L-003 (Rosreestr registration requirements) — pending specialist validation.

### 2.2 Property Rights

- Ownership rights (права собственности) are recorded as references to EGRN extracts.
- Property rights references link to D7 documents (EGRN extract documents).
- Ownership verification is a compliance check (D16) via Rosreestr data (D19).

**Legal assumption:** L-003 — pending specialist validation.

---

## 3. Property Rights and Ownership Records (D5/D6/D16)

### 3.1 Ownership Verification

- Ownership of a property is verified via EGRN extract (D7 document + D8 OCR extraction).
- Ownership risk is scored by D16 (minor owners, mortgages, restrictions).
- Compliance clearance (D16) is required before deal completion (INV-025).

**Legal assumption:** L-002 (115-ФЗ AML obligations), L-003 (Rosreestr) — pending specialist validation.

### 3.2 Transaction Participants

| Participant | Role in Transaction | Domain |
|-------------|---------------------|--------|
| Buyer / Purchaser | Acquires property | D4 (Client/Counterparty) |
| Seller / Vendor | Disposes of property | D4 (Client/Counterparty) |
| Landlord | Rents out property | D4 |
| Tenant (renter) | Rents property | D4 (note: "tenant" here = renter, not data-tenant) |
| Agent / Realtor | Represents a party | D1 (User) + D3 (Relationship) |
| Notary | Notarizes documents | External (D19 integration) |
| Bank | Provides mortgage/payment | External (D19 integration) |
| Rosreestr | Registers rights | External (D19 integration) |

**Note:** The word "tenant" in Russian real estate (арендатор = renter) is distinct from the data-isolation concept "tenant" (B09). These are never conflated.

---

## 4. Purchase and Sale Lifecycle (D6)

### 4.1 Stages (Russian context)

| Stage | Description | Russian Context |
|-------|-------------|-----------------|
| Initiation | Deal created, parties assigned | ДКП negotiation begins |
| Verification | Documents verified | EGRN extract, passport, ownership check |
| Mortgage | Financing in progress | Bank mortgage approval |
| Registration | Rights registration | Rosreestr registration (госрегистрация) |
| Closing | Transaction complete | Payment, handover, final registration |

### 4.2 Deal Completion Preconditions (INV-025)

- All documents verified and accepted (D7)
- Compliance cleared (D16)
- Financial intent recorded and approved (D9)
- Registration status confirmed (via D19 Rosreestr)

**Legal assumption:** L-003 (Rosreestr registration), L-004 (ДКП document requirements) — pending specialist validation.

---

## 5. Rental Lifecycle (D5/D6)

**Where supported:** Rental is a deal type (rental | sale) in D6.

- Rental deals follow a simplified lifecycle vs. sale.
- Rental agreements are documents (D7) with their own lifecycle.
- Rental parties: landlord + tenant (renter) (D4).

**Note:** Rental lifecycle specifics (registration requirements, deposit rules) depend on L-003/L-004 validation.

---

## 6. Documents and Legal Evidence (D7/D8)

### 6.1 Document Types (Russian real estate)

| Document Type | Purpose | Legal Basis |
|---------------|---------|-------------|
| Passport | Identity verification | 152-ФЗ (personal data) |
| EGRN Extract | Ownership rights evidence | Rosreestr |
| Purchase Agreement (ДКП) | Sale contract | Civil Code of RF |
| Mortgage Contract | Financing agreement | Federal Law on Mortgage |
| Rental Agreement | Lease contract | Civil Code of RF |
| Act of Acceptance | Handover confirmation | Civil Code of RF |

### 6.2 ДКП → Contract Normalization (D8)

- ДКП (договор купли-продажи) is normalized to a contract representation.
- Normalization is data extraction, not legal determination.
- Human legal review required for ДКП normalization (L-004 pending).

**Legal assumption:** L-004 (ДКП/contract document requirements), L-005 (electronic document/signature validity) — pending specialist validation.

### 6.3 Document Lifecycle

UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY → ROUTED → ARCHIVED (from .hermes.md and B06).

---

## 7. Tax and Accounting Concepts (D9/D10)

### 7.1 Russian Tax Regimes (D10)

| Regime | Description | Applicability |
|--------|-------------|---------------|
| USN | Simplified taxation system | Small/medium agencies |
| OSNO | General taxation system | Larger agencies |
| ENVD | Unified tax on imputed income | Specific activities |
| PSN | Patent taxation system | Individual entrepreneurs |
| NPD | Tax on professional income | Self-employed realtors |

**Legal assumption:** L-002 (tax regimes correct application) — pending specialist validation.

### 7.2 Financial Accounting (D9)

- Chart of accounts per tenant (Russian chart of accounts).
- Posting rules are deterministic and auditable (INV-035).
- Financial intent requires human approval before posting (INV-036).
- Money movement is L5 human-only — AI never initiates (ADR-P0.6-A-008).

### 7.3 Tax Reporting

- Regulatory reports generated per tax regime (D10).
- Submission requires human review (L5 human-only, INV-042).

---

## 8. Regulatory Validation Boundaries

| Domain | Regulatory Boundary | Legal Assumption | Validation Required Before |
|--------|--------------------|------------------|---------------------------|
| D5 Property | Cadastral identity, property rights | L-003 | Property/Rosreestr integration |
| D6 Deal | Purchase/sale lifecycle | L-003, L-004 | Deal completion implementation |
| D7/D8 Documents | ДКП, electronic signatures | L-004, L-005 | Document intelligence implementation |
| D9/D10 Tax | Tax regimes, reporting | L-002 | Accounting/tax implementation |
| D16 Risk/Compliance | AML, ownership checks | L-002, L-003 | Compliance implementation |
| D20 Admin | Data retention, localization | L-006, L-007 | Retention/deletion implementation |

### 8.1 Legal Assumptions L-001–L-007

Recorded from Package A (A12). These are **unresolved validation dependencies** — not legal conclusions:

| ID | Question | Domain | Status |
|----|----------|--------|--------|
| L-001 | 152-ФЗ personal data compliance requirements | D10, D16 | **UNRESOLVED** — pending legal specialist |
| L-002 | 115-ФЗ anti-money laundering obligations | D10, D16 | **UNRESOLVED** — pending legal specialist |
| L-003 | Rosreestr registration requirements | D5, D10 | **UNRESOLVED** — pending legal specialist |
| L-004 | ДКП/contract document requirements | D7, D8 | **UNRESOLVED** — pending legal specialist |
| L-005 | Electronic document/signature legal validity | D7, D19 | **UNRESOLVED** — pending legal specialist |
| L-006 | Data retention periods per Russian law | A09 Section 13 | **UNRESOLVED** — pending legal specialist |
| L-007 | Data localization for Russian citizen personal data | A09 Section 5 | **UNRESOLVED** — pending legal specialist |

**Rule:** L-001–L-007 are recorded as assumptions, not requirements. They do not block design of non-regulatory domains (D1–D4, D11–D15, D17–D20). They block implementation of D10 and D16 until legal specialist validation.

---

## 9. What Is NOT Modeled (No Invented Legal Requirements)

The following are explicitly NOT included because they would invent legal requirements:

- No specific tax rates (rates are configuration, not architecture)
- No specific Rosreestr API contract (integration is D19; contract is external)
- No specific document content requirements (content is D7/D8; legal validity is L-004)
- No specific retention periods (periods are L-006, pending validation)
- No specific data localization requirements (localization is L-007, pending validation)
- No legal advice provision (platform supports checks; legal conclusions require specialist — A09)

---

## 10. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-005 (Property Management), RP-006 (Transaction Lifecycle Management), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-009 (Russian Legal and Regulatory Alignment), RP-011 (Intelligent Analysis and Risk Detection), RP-017 (Security and Tenant Isolation).
