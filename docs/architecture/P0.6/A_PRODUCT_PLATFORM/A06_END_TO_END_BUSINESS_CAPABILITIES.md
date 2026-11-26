# A06 — End-to-End Business Capabilities

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A06  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. Overview

This artifact describes complete business journeys (end-to-end capabilities) rather than isolated screens or CRUD modules. Each journey shows how data and responsibility move across capabilities (A05 domains). Variations are provided for independent professionals, teams, and agencies.

Document lifecycle states referenced throughout: UPLOADED → VALIDATED → ACCEPTED → PROCESSING → ANALYZED → READY → ROUTED → ARCHIVED.

---

## 2. Journey Catalog

### J1. Professional Onboarding (Independent Professional)

**Actor:** Independent realtor/agent  
**Goal:** Begin operating on the platform as an individual

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Register personal account | D1 Identity | User creates personal identity |
| 2 | Complete personal profile | D1 Identity | Personal details, contact info |
| 3 | Set up personal workspace | A04 model | User-owned workspace created |
| 4 | Configure AI policy (personal) | D13 AI Agents | User sets autonomy preferences |
| 5 | Import/migrate existing clients | D3 CRM, D4 Clients | Client records created under personal ownership |
| 6 | Configure notifications | D17 Notifications | Notification preferences |

**Variation (agency-affiliated):** User joins an organization via invitation (D2), gains organization workspace, personal data may be transferred to org ownership.

---

### J2. Organization Creation

**Actor:** Agency owner / management  
**Goal:** Establish an organization on the platform

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Register organization | D2 Organizations | Org record, legal form, tax regime |
| 2 | Map organization to tenant | A04 model, C (DB) | Tenant created for data isolation |
| 3 | Configure organization settings | D2, D10 | Tax regime, document templates, AI policies, feature flags |
| 4 | Invite first members (admin) | D2 | Membership created, role assigned |
| 5 | Set up teams | D2 | Team structure defined |
| 6 | Configure integrations | D19 | Bank, Rosreestr, notary, listing portal adapters |

**Responsibility:** Organization admin owns org setup and ongoing governance.

---

### J3. Team Formation

**Actor:** Organization admin / team lead  
**Goal:** Create a team within an organization

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Create team | D2 | Team record within organization |
| 2 | Add team members | D2 | Team memberships, roles |
| 3 | Assign team workspace | A04 model | Team workspace within org workspace |
| 4 | Define team processes | D11 BPM | Team-specific workflow templates |
| 5 | Assign team leads | D2 | Team lead role, delegation rights |

**Variation:** Independent professionals do not form teams (operate solo). Teams exist within agencies.

---

### J4. Lead Acquisition

**Actor:** Agent / realtor  
**Goal:** Acquire and register a new lead

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Create client record | D4 Clients | Client data, source, status=lead |
| 2 | Log initial interaction | D3 CRM | Interaction record |
| 3 | Assign relationship stage | D3 CRM | Relationship stage progression |
| 4 | Create follow-up task | D18 Tasks | Task assigned to agent |
| 5 | Notify team (if agency) | D17 Notifications | Team notified of new lead |

**Data flow:** Client → CRM relationship → Task → Notification.

---

### J5. Client Qualification

**Actor:** Agent / sales manager  
**Goal:** Qualify the lead as a viable client

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Conduct qualification conversation | D3 CRM | Interaction logged |
| 2 | Record qualification criteria | D4 Clients | Client needs, budget, timeline, preferences |
| 3 | Run regulatory/KYC check | D10 Tax/Regulatory | Compliance check on client |
| 4 | Update client status | D4 Clients | Client qualified / disqualified |
| 5 | Create qualification task | D18 Tasks | Follow-up task for next step |

**Responsibility:** Agent performs qualification; sales manager may escalate.

---

### J6. Relationship Development

**Actor:** Agent  
**Goal:** Develop and maintain client relationship

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Log interactions | D3 CRM | Call, meeting, message records |
| 2 | Share property matches | D5 Property, D3 CRM | Property recommendations to client |
| 3 | Schedule viewings | D18 Tasks/Calendar | Viewing tasks, calendar entries |
| 4 | Update relationship stage | D3 CRM | Stage progression |
| 5 | Record client feedback | D3 CRM | Feedback in client record |

**Data flow:** Interactions → Relationship stage → Property matches → Viewings.

---

### J7. Property Acquisition and Listing

**Actor:** Agent / realtor  
**Goal:** Acquire a property and create a listing

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Intake property data | D5 Property | Property record, cadastral number |
| 2 | Upload property documents | D7 Documents | Ownership docs, extracts (UPLOADED state) |
| 3 | OCR + intelligence processing | D8 OCR/Intel | Text extraction, classification, field extraction |
| 4 | Verify documents | D7 + human review | Document validation, state progression |
| 5 | Create listing | D5 Property | Listing record, publication status |
| 6 | Publish to portals (optional) | D19 Integrations | Outbound to listing portals |
| 7 | Match with clients | D5 Property, D3 CRM | Matching criteria, client notification |

**Data flow:** Property → Documents → OCR → Verification → Listing → Matches → Clients.

---

### J8. Property Matching

**Actor:** Agent / AI agent  
**Goal:** Match properties to client requirements

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Define matching criteria | D4 Clients, D5 Property | Client preferences, property attributes |
| 2 | AI-assisted matching | D13 AI Agents | AI recommends matches (recommendation only) |
| 3 | Agent reviews matches | Agent | Human validation of AI recommendations |
| 4 | Present matches to client | D3 CRM, D17 Notifications | Client notified of matches |
| 5 | Record client response | D3 CRM | Feedback logged, relationship updated |

**AI boundary:** AI recommends; agent selects and presents (human approval for client-facing recommendations).

---

### J9. Deal Initiation

**Actor:** Agent  
**Goal:** Initiate a deal for a qualified client and property

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Create deal record | D6 Deal | Deal data, parties (client, counterparty), property |
| 2 | Assign deal stage | D6 Deal | Stage = initiation |
| 3 | Create deal workflow | D11 BPM | Deal-specific workflow from template |
| 4 | Assign responsible agent | D2, D18 | Task assignment |
| 5 | Notify parties | D17 Notifications | Client/counterparty notified (portal) |

**Data flow:** Client + Property → Deal → Workflow → Tasks → Notifications.

---

### J10. Negotiation and Transaction Coordination

**Actor:** Agent / sales manager  
**Goal:** Coordinate negotiation and transaction

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Log negotiation interactions | D3 CRM, D6 Deal | Negotiation history |
| 2 | Exchange documents | D7 Documents | Offer, counter-offer, contracts (versioned) |
| 3 | Document intelligence processing | D8 OCR/Intel | Contract analysis, field extraction |
| 4 | Risk and compliance checks | D16 Risk/Compliance | Ownership risk, restrictions, mortgage checks |
| 5 | Escalate issues | D12 Automation, D17 | Escalation to sales manager if needed |
| 6 | Update deal stage | D6 Deal | Stage progression |

**Responsibility:** Agent coordinates; sales manager escalates; compliance reviews risks.

---

### J11. Document Preparation and Verification

**Actor:** Transaction coordinator / agent  
**Goal:** Prepare and verify transaction documents

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Prepare documents | D7 Documents | Document drafting, UPLOADED state |
| 2 | OCR processing | D8 OCR/Intel | Text extraction, ДКП→contract normalization |
| 3 | Classification & extraction | D8 OCR/Intel | Document type, key fields extracted |
| 4 | Human review | D8 + reviewer | Reviewer approves/rejects (OCR review routes) |
| 5 | Verification | D7 Documents | State → VALIDATED → ACCEPTED |
| 6 | Route to deal | D7, D6 | Document linked to deal (ROUTED state) |

**Data flow:** Document → OCR → Classification → Review → Verification → Deal linkage.

---

### J12. Financial Tracking

**Actor:** Agent / accountant / agency management  
**Goal:** Track deal financials

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Record financial intent | D9 Accounting | Deal financial intent (commission, deposit, expenses) |
| 2 | Apply posting rules | D9 Accounting | Posting rules (agency commission, client deposit) |
| 3 | Create ledger entries | D9 Accounting | Tenant-level ledger entries |
| 4 | Record payment | D19 Integrations (bank) | Payment notification from bank |
| 5 | Reconcile | D9 Accounting | Reconciliation against bank data |
| 6 | Generate financial report | D15 Accounting/Reports | Financial statement per tenant |

**Data flow:** Deal → Financial intent → Posting rules → Ledger → Bank payment → Reconciliation → Report.

**AI boundary:** Financial intent preparation by AI requires human approval before posting (RP-012, RP-013).

---

### J13. Legal and Regulatory Checks

**Actor:** Compliance officer / agent  
**Goal:** Ensure deal complies with Russian law

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Run compliance checks | D16 Risk/Compliance | Deal completeness, risk scoring |
| 2 | Check ownership/restrictions | D16, D19 (Rosreestr) | Ownership, minors, mortgage, restrictions |
| 3 | Tax regime validation | D10 Tax/Regulatory | Correct tax regime applied |
| 4 | Regulatory reporting | D10 | Reports to authorities if required |
| 5 | Clear deal for completion | D16 | Compliance clearance |

**Legal validation:** Legal conclusions require specialist legal validation (A09). Platform supports checks; does not provide legal advice.

---

### J14. Transaction Completion

**Actor:** Agent / notary / bank  
**Goal:** Complete the transaction

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Verify all preconditions | D6 Deal, D16 | All checks passed, documents verified |
| 2 | Notarize documents (external) | D19 Integrations (notary) | Notary executes notarization externally |
| 3 | Record notarization status | D7 Documents | Document state updated |
| 4 | Process payment | D19 Integrations (bank) | Money movement via bank |
| 5 | Mark deal complete | D6 Deal | Deal state = completed |
| 6 | Archive documents | D7 Documents | Documents → ARCHIVED state |
| 7 | Post financial entries | D9 Accounting | Final ledger entries |

**Data flow:** Preconditions → Notarization → Payment → Completion → Archive → Accounting.

---

### J15. Post-Transaction Relationship Management

**Actor:** Agent  
**Goal:** Maintain relationship after transaction

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | Post-transaction follow-up | D3 CRM | Follow-up interaction logged |
| 2 | Request feedback/review | D17 Notifications | Client feedback request |
| 3 | Update client status | D4 Clients | Client = post-transaction |
| 4 | Create future contact tasks | D18 Tasks | Reminders for future engagement |
| 5 | Referral tracking | D3 CRM | Referral relationships recorded |

---

### J16. Management and Performance Analysis

**Actor:** Agency owner / management / sales manager  
**Goal:** Analyze performance and make decisions

| Step | Action | Capability | Data/Responsibility |
|------|--------|------------|---------------------|
| 1 | View dashboards | D15 Analytics | Organization-wide metrics |
| 2 | Review deal pipeline | D6, D15 | Pipeline by agent/stage |
| 3 | Review financials | D9, D15 | Tenant-level financial statements |
| 4 | Review agent performance | D15 | Performance per agent/team |
| 5 | Review compliance | D16 | Compliance status, audit flags |
| 6 | Make decisions / adjust processes | D11 BPM, D2 | Process/template adjustments |

**Data flow:** Deal + Financial + Activity data → Metrics → Dashboards → Decisions.

---

## 3. Data & Responsibility Flow Summary

```
Client/Lead (J4) → Qualification (J5) → Relationship (J6)
                    ↓
             Property (J7) → Matching (J8)
                    ↓
             Deal Initiation (J9)
                    ↓
      Negotiation (J10) ↔ Documents (J11) ↔ Financial (J12)
                    ↓
          Legal/Regulatory (J13) → Completion (J14)
                    ↓
          Post-transaction (J15) → Management Analysis (J16)
```

Cross-cutting: Audit trail (all steps), Notifications (all steps), Tasks (all steps), AI assistance (J8, J11, J12 with human approval).

---

## 4. Variations by User Type

| Journey | Independent Professional | Team (Agency) | Agency |
|---------|-------------------------|---------------|--------|
| Onboarding (J1) | Personal account, no org | Via org invitation | Org creation first |
| Organization (J2) | N/A | Joins existing org | Creates org |
| Team (J3) | N/A | Team lead forms team | Admin approves teams |
| Lead→Deal (J4-J14) | Solo, personal ownership | Team-shared, org ownership | Org-wide, management oversight |
| Financial (J12) | Personal accounting | Org accounting | Org accounting + management reports |
| Compliance (J13) | Self-service checks | Org compliance | Dedicated compliance officer |
| Analysis (J16) | Personal analytics | Team analytics | Organization-wide dashboards |

---

## 5. Principles Addressed

RP-001 (Unified Platform), RP-004 (Relationship Management), RP-005 (Property Management), RP-006 (Transaction Lifecycle Management), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-009 (Russian Legal and Regulatory Alignment), RP-011 (Intelligent Analysis and Risk Detection), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-014 (Business Process Automation), RP-015 (Management Transparency).

---

## 6. Packages Responsible

- **A (this package):** End-to-end journeys (this artifact).
- **B (Domain Architecture):** Deal, client, property, document domain models supporting journeys.
- **C (Database Architecture):** Schema supporting journey state transitions.
- **D (Backend Architecture):** APIs implementing journey steps.
- **E (AI Architecture):** AI assistance in matching, document processing, financial preparation.
- **F (Frontend Architecture):** UI for each journey step.
- **G (Security & Compliance):** Compliance checks, audit trail for journeys.
