# A07 — AI-Native Platform & Autonomy Model

**Package:** P0.6-A — Product & Platform Architecture  
**Artifact:** A07  
**Status:** Draft (PROPOSED — pending owner review)  
**Mode:** Architecture design only — no implementation

---

## 1. AI as an Integrated Platform Capability

Per owner decision 3.3 (Hybrid AI autonomy), AI is **not** an add-on or wrapper. It is an integrated platform capability operating on REALTOROS's unified data model (RP-003), unified knowledge base (RP-010), documents (RP-007), deals (RP-006), and financial data (RP-008). Every consequential AI action is attributable, auditable, and governed by permissions (RP-012, RP-013).

AI infrastructure (current evidence): Qwen2.5-32B at localhost:8002 (llama.cpp server); OCRNode (Tesseract 5, CPU-only, rus+eng). These are platform-internal services, not product constraints.

---

## 2. AI Agents and Responsibilities

| Agent | Responsibilities | Autonomy Level | Human Approval Required |
|-------|-----------------|----------------|------------------------|
| Document Intelligence Agent | OCR text processing, document classification, field extraction, ДКП→contract normalization | L2 (preparation) | Yes — for consequential extraction |
| Deal Matching Agent | Property-client matching recommendations | L1 (recommendation) | Yes — agent selects/presents |
| Deal Risk Agent | Deal completeness scoring, risk detection, compliance flagging | L2 (preparation) | Yes — compliance officer reviews |
| Financial Intent Agent | Financial intent preparation (commission, deposit, posting) | L2 (preparation) | Yes — human approves before posting |
| Knowledge Agent | Knowledge retrieval, grounding, document-to-knowledge sync | L1 (recommendation) | No — read-only grounding |
| Task Automation Agent | Rule-based task creation, reminders, escalation | L3 (within policy) | No — within granted automation policy |
| Communication Agent | Draft messages, notification content | L1 (recommendation) | Yes — user sends |

**Autonomy levels:**
- **L0 — Human only:** Human performs action; AI may observe/log.
- **L1 — AI recommendation:** AI proposes; human decides and executes.
- **L2 — AI preparation:** AI prepares draft/artifact; human reviews and approves execution.
- **L3 — AI execution with prior authorization:** AI executes within a specific, pre-authorized action and scope.
- **L4 — AI autonomous execution within granted policy:** AI executes autonomously within an organization-granted policy (low-risk, repeatable); auditable, revocable.
- **L5 — Human-only decision:** AI may not act; exclusively human (legal judgments, financial commitments, externally consequential acts).

---

## 3. Separation of AI Action Modes

| Mode | Definition | Examples | Approval |
|------|-----------|----------|----------|
| **AI recommendation** | AI suggests; human decides | Property matches, risk flags, document classifications | Human decides |
| **AI preparation** | AI drafts/prepares; human reviews | Contract field extraction, financial intent drafts, message drafts | Human reviews & approves |
| **AI execution with prior authorization** | AI executes a specific pre-authorized action | Task creation, reminder sending, status updates | Pre-authorized per action |
| **AI autonomous execution within granted policy** | AI executes within org-granted policy | Auto-matching within criteria, auto-task creation from triggers | Policy-granted, auditable, revocable |
| **Human-only** | AI cannot act | Legal judgments, money movement decisions, notarization, regulatory filings | Human exclusively |

---

## 4. Context & Knowledge Access

- **Unified knowledge base (RP-010):** AI agents access organization-scoped knowledge (documents, deal history, regulation updates).
- **Retrieval and grounding:** Knowledge retrieval service grounds AI responses in organization documents and deal context. Retrieval is auditable (which documents were used).
- **User and organization-specific context:** AI context includes the user's current workspace, organization, tenant, role, and permissions. Cross-organization data is never included in another organization's AI context.
- **Personal data boundary:** AI processing of personal data (clients, counterparties) is scoped to the owning organization and subject to Russian personal-data law (RP-009).

---

## 5. Action Authorization

| Action Category | AI Mode | Authorization | Audit |
|-----------------|---------|---------------|-------|
| Document OCR/classification | L2 preparation | Human reviewer approves | Full audit |
| Property-client matching | L1 recommendation | Agent selects | Audit of recommendations |
| Deal risk/compliance scoring | L2 preparation | Compliance officer reviews | Full audit |
| Financial intent preparation | L2 preparation | Human approves before posting | Full audit |
| Task creation (rule-based) | L3/L4 | Within automation policy | Audit |
| Message drafting | L1 recommendation | User sends | Audit |
| Money movement | L5 human-only | Never AI | N/A (AI prohibited) |
| Legal judgments | L5 human-only | Never AI | N/A (AI prohibited) |
| Regulatory filings | L5 human-only | Never AI | N/A (AI prohibited) |
| Notarization | L5 human-only | Never AI | N/A (AI prohibited) |

**Financial, legal, personal-data, externally consequential:** Always require human authorization (L1 or L2 minimum); never L4 autonomous.

---

## 6. Confidence and Uncertainty

- Every AI output carries a confidence score and uncertainty flag.
- Low-confidence outputs require human review (escalate to L1/L2).
- Confidence thresholds are configurable per organization and per action type.
- Uncertainty is surfaced to the user with explanation; AI cannot hide uncertainty.

---

## 7. Risk Classification

| Risk Level | Examples | AI Mode | Approval |
|------------|----------|---------|----------|
| Low | Task creation, status updates, reminders | L3/L4 | Policy-granted |
| Medium | Document classification, property matching, message drafting | L1/L2 | Human review |
| High | Financial intent, contract extraction, compliance scoring | L2 | Human approval before execution |
| Critical | Money movement, legal judgments, regulatory filings, notarization | L5 human-only | AI prohibited |

---

## 8. Error Handling and Escalation

- AI errors are captured in the audit trail with context (input, output, confidence, user, organization).
- Failed AI actions are routed to a DLQ (dead-letter queue) with retry and escalation.
- Escalation path: AI error → human reviewer → organization admin → platform support.
- Users can override/revert AI actions within their permissions.
- Agent-to-agent coordination failures are escalated to a human coordinator.

---

## 9. Agent-to-Agent Coordination

- Multiple AI agents may participate in a single workflow (e.g., Document Intelligence → Deal Risk → Financial Intent).
- Coordination is orchestrated by the platform workflow engine (D11/D12), not by agents directly.
- Each agent's output is attributable and auditable; handoffs between agents are logged.
- Cross-agent context sharing respects organization/tenant boundaries.

---

## 10. User and Organization-Specific Context

- AI context is scoped to the user's current workspace and organization.
- An organization's AI policy defines its autonomy levels, approval rules, and permitted actions.
- A user acting in Organization A cannot trigger AI actions on Organization B's data.
- Independent professionals have personal AI policies scoped to their personal data.

---

## 11. Auditability

- Every AI action is logged: agent, action, input, output, confidence, user, organization, tenant, timestamp, approval status.
- AI audit trail is immutable and part of the platform audit trail (A08, A09).
- AI actions are attributable to the user/organization that triggered or authorized them (RP-013).

---

## 12. Principles Addressed

RP-001 (Unified Platform), RP-003 (Unified Data Model), RP-007 (Document Management and Intelligence), RP-008 (Financial Accounting), RP-009 (Russian Legal and Regulatory Alignment), RP-010 (Unified Knowledge Base), RP-011 (Intelligent Analysis and Risk Detection), RP-012 (Hybrid AI Autonomy), RP-013 (Human Control and Accountability), RP-017 (Security and Tenant Isolation).

---

## 13. Packages Responsible

- **A (this package):** AI autonomy model, levels, boundaries (this artifact).
- **E (AI Architecture):** AI agent implementation, tool authorization, LLM/OCR integration.
- **D (Backend Architecture):** AI action authorization APIs, audit logging.
- **G (Security & Compliance):** AI permission model, audit of AI actions.
- **B (Domain Architecture):** AI policy, AI action domain entities.
