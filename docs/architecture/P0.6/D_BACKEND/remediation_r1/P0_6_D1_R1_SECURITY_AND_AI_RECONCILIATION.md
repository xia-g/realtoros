# P0.6-D1-R1 SECURITY AND AI RECONCILIATION
## Hard Legal Execution Gates (L-001..L-007) & AI Actor Attribution

**Role:** Hermes — Chief Architect / Backend Architecture Lead  
**Package:** `pkg-backend-002` (Backend Architecture P0.6-D)  
**Remediation Phase:** P0.6-D1-R1  
**Baseline Git Commit:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Target Specifications:** `C11_DATABASE_SECURITY_MODEL.md`, `C14`, `ADR-P0.6-C-008`  
**Findings Resolved:** `D1-HIGH-05`, `D1-LOW-03`  
**Date:** 2026-11-22

---

## 1. Hard Legal Validation Execution Gates (D1-HIGH-05 / ADR-P0.6-C-008)

Package C C14 and `ADR-P0.6-C-008` mandate that unresolved legal requirements L-001 through L-007 (152-FZ PII, 115-FZ AML, Rosreestr registration, DKP contracts, electronic signatures, retention periods, data localization) are **strict execution blockers** for regulatory domains D10 and D16.

### 1.1 Enforcement Contract in AI Gateway
In D10, the AI Gateway now implements an unconditional pre-flight check before executing any tool or operation belonging to:
- **D10 (Russian Tax & Regulatory Support):** Tax calculations, fee structures, regime advice.
- **D16 (AML, Risk & Compliance):** 115-FZ AML screening overrides, politically exposed persons clearing, transaction risk overrides.

```python
async def preflight_legal_gate(tool_name: str, domain_id: str, tenant_id: UUID) -> None:
    if domain_id in ("D10", "D16"):
        # Check canonical registry in app.regulatory_tax_regimes or tenant policy
        if not await is_legal_signoff_recorded(domain_id, tenant_id):
            raise LegalGateBlockedError(
                f"Operation '{tool_name}' in domain '{domain_id}' is hard-blocked by legal gates "
                f"L-001..L-007 pending formal specialist legal validation."
            )
```

No AI agent—regardless of its configured autonomy level (even L3 or L4)—is permitted to bypass this gate. The action can proceed only after a qualified human legal officer reviews and signs off via Gate G5.

---

## 2. AI vs. Human Identity & Dual Attribution (D1-LOW-03)

In accordance with Package C C09 §4.1 (`ck_audit_actor_attribution`) and C10 §6:

### 2.1 AI Agent Session Binding
When an LLM agent executes an authorized tool call:
- Binds via `app.bind_session(tenant_id, NULL, 'SERVICE', service_id=str(agent_session_id))`.
- `actor_type = 'SERVICE'`
- `user_id = NULL`
- `service_id = str(agent_session_id)`
- Audit trail in `audit.audit_records` records `actor_user_id = NULL` and `actor_service_id = str(agent_session_id)`.

### 2.2 Human Approval Binding
When an agent action is suspended for human approval (G1-G5) and a human operator grants approval:
- The approval endpoint executes via `app.bind_session(tenant_id, user_id=human_user_id, 'USER', NULL)`.
- `actor_type = 'USER'`
- `user_id = human_user_id`
- `service_id = NULL`
- Audit trail records `actor_user_id = human_user_id` and `actor_service_id = NULL`.
- The executed action references both the original agent proposal ID (`approval.proposal_id`) and the human approver in `statement_metadata` JSONB.

This dual attribution guarantees complete accountability without violating database check constraints.

---

## 3. Cryptographic Secret Management & Zero-Trust Auth

1. **Password Storage:** Enforced with **Argon2id** (`m=65536, t=3, p=4`) per `C11`.
2. **Integration Secrets at Rest:** Passwords, API tokens, and private keys stored in `app.integration_adapters` are encrypted using **AES-256-GCM** with tenant-derived cryptographic keys.
3. **JWT Security:** Tokens signed using EdDSA/RS256; tenant context derived exclusively from claims (`tid`), completely disallowing client header spoofing (`X-Tenant-ID`).
