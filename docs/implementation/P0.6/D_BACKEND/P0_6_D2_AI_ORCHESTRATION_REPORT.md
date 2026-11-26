# REALTOROS — P0.6-D2 AI ORCHESTRATION & GOVERNANCE REPORT

**Package:** `pkg-backend-002`  
**Phase:** P0.6-D Backend Architecture Alignment & Implementation  
**Status:** COMPLETE & VERIFIED

---

## 1. Hybrid AI Autonomy Model (RP-012)

The REALTOROS AI orchestration engine implements hybrid autonomy with strict boundaries defined in Package D (D10):

| Autonomy Level | Definition | Permitted Scope | Human Approval Required? |
|---|---|---|---|
| **L0** | Read-Only / Information Retrieval | Semantic search, knowledge queries, property matching | No |
| **L1** | Suggestion / Drafting | Drafting descriptions, message suggestions | No |
| **L2** | Reversible Routine Tasks | Auto-tagging, formatting, address normalization | No |
| **L3** | Semi-Autonomous with Policy | Scheduling viewing bookings, SLA reminders | Tenant policy defined |
| **L4** | High Autonomy with Post-Audit | OCR document field extraction, batch classification | Audited post-execution |
| **L5** | Fully Autonomous Unsupervised | Unsupervised contractual / financial commitments | **STRICTLY PROHIBITED** |

**Enforcement:** `backend/platform/ai_gateway/autonomy.py:AutonomyEvaluator` unconditionally rejects any execution request specifying level `L5` (`AutonomyPolicyViolationError`).

---

## 2. Governed Human Approval Gates (G1–G5) (RP-013)

Consequential or irreversible operations require explicit human authorization before execution proceeds:

- **G1 (Client Communication Gate):** Direct outgoing communication to clients or counterparties that is not strictly templated.
- **G2 (Legal & Signature Gate):** Submission of documents to Rosreestr, electronic signature signing, contract generation.
- **G3 (Deal Stage Advancement Gate):** Advancing deal milestone, initiating registration, financial milestone triggering.
- **G4 (Financial & Ledger Gate):** Escrow payouts, commission disbursements, direct bank ledger postings.
- **G5 (Compliance Override Gate):** Overriding AML/Rosfinmonitoring alerts or sanction flags.

### 2.1 Suspended Action Lifecycle
1. AI Agent requests tool execution with `required_gate`.
2. `AIOrchestrationService` suspends tool execution, generates `AgentActionApproval` record with status `SUSPENDED`, and logs audit trail.
3. Only an authenticated human user (`actor_type == "USER"`) can call `grant_approval()`. Service or worker actors attempting to self-approve are rejected.

---

## 3. Fail-Closed Legal Validation Gates (L-001..L-007)

In accordance with Owner Decision P0.6-B (ADR-P0.6-C-008, C14), seven Russian legal and regulatory requirements remain unresolved and require specialist legal review:
- **L-001:** 152-FZ Personal Data Protection
- **L-002:** 115-FZ Anti-Money Laundering (AML) / Rosfinmonitoring
- **L-003:** Rosreestr Electronic Registration Protocols
- **L-004:** DKP Contract Standard Templates
- **L-005:** Electronic Signature Validity (63-FZ)
- **L-006:** Document Retention Periods
- **L-007:** Data Localization Compliance

**Enforcement:**
- Domains **D10 (Russian Tax & Regulatory Support)** and **D16 (Risk Detection & Compliance)** are fail-closed.
- Any tool invocation targeting D10 or D16 unconditionally raises `LegalGateBlockedError` (HTTP 403 RFC 7807) unless explicit specialist legal sign-off has been registered in `LegalGateRegistry`.
- Automated Verification: Verified in `tests/target/test_ai_autonomy_and_legal_gates.py` and `tests/target/test_api_routes.py`.
