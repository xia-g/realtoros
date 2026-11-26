# P0.6-D SECURITY AND AI REVIEW — Package D (pkg-backend-002)

## 1. Review Header

| Attribute | Value |
|-----------|-------|
| **Review** | Independent Architecture Acceptance Review — P0.6-D1 |
| **Artifacts reviewed** | D06 (Auth & Security Integration), D10 (AI Orchestration & Autonomy Gates), D05 (API Architecture — security-relevant parts), D07 (Tenant Context — security-relevant parts) |
| **Canonical inputs** | Package C C04 (tenancy & RLS), C11 (database security model), Package A ADR-P0.6-A-003/008, Package B ADR-P0.6-B-005/008, RP-012, RP-013, RP-017 |
| **Review date** | 2026-11-22 |
| **Method** | Static document-against-document comparison (read-only; no runtime verification) |

## 2. Scope

Verify per the review mandate (Sections H and I):
- EdDSA JWT verification (D06 vs C11).
- Argon2id password handling (D06 vs C11).
- RBAC and organization membership (D06 vs B09/B11).
- Actor taxonomy (USER / SERVICE / WORKER) (D06 vs C04 §3.1).
- Service identities (D06/D07 vs C04 roles).
- Tenant isolation (D05/D06/D07 vs C04).
- Secret management (D06).
- No privilege escalation (D06/D07 vs C04 role matrix).
- No accidental trust in client-supplied tenant identifiers (D05 vs C04 §15).
- L0–L5 autonomy (D10 vs Package A/B).
- G1–G5 approval gates (D10 vs Package A/B).
- Human accountability (D10 vs RP-013).
- Prohibited L5 operations (D10 vs ADR-P0.6-A-008).
- Auditability of AI actions (D10 vs C09).
- Authorization enforcement (D10 vs RP-012/013).
- Separation of AI identity from human identity (D10 vs C09 ck_audit_actor_attribution).

## 3. Findings — Authentication and Security

### Finding D1-SEC-01 (High) — Client-supplied `X-Tenant-ID` can override JWT-bound tenant

D05 §2.1 `get_tenant_context`:
```python
tenant_id = UUID(x_tenant_id or claims.get("default_tenant_id"))
```
The `X-Tenant-ID` request header is accepted from the client and used if present, falling back to the JWT `tid` claim. This means the tenant bound by `app.bind_session` can be client-chosen.

C04 §15 residual assumption 2 (C15 §11): "RLS cannot validate entitlement to the claimed tenant. A process that can call `bind_session` can bind any tenant id. Authorization is A09/B11 middleware work." There is no application-layer authorization check in D05 that the actor is a member of the claimed tenant before `bind_session` is invoked.

**Evidence:** D05 §2.1 lines 72–88; C04 §15 assumption 2; C15 §11 residual assumption 2.

**Architectural impact:** A client can supply an arbitrary `X-Tenant-ID`. RLS will confine data access to that tenant, but nothing in Package D prevents the actor from choosing and binding a tenant they do not belong to. This is a tenant-isolation bypass vector at the application boundary — the database enforces "you only see this tenant's rows" but not "you may not claim this tenant."

**Required correction:** Derive `tenant_id` solely from authenticated JWT `tid` claim (or server-side membership resolution). Remove client `X-Tenant-ID` override. Add explicit authorization check that the actor is a member of the bound tenant before invoking `app.bind_session`.

**Acceptance criteria:** `tenant_id` derived only from JWT claims; no client header override; membership authorization check precedes `bind_session`; cross-tenant access attempt returns 403.

---

### Finding D1-SEC-02 (Medium) — Actor taxonomy mapping to C04 settings not fully specified

D06 §1.2 defines actor taxonomy USER / SERVICE / WORKER. C04 §3.1 defines `app.current_user_id` as `''` for non-human actors and `app.current_actor_type` as USER/SERVICE/WORKER. C09 `ck_audit_actor_attribution` requires USER → (user_id set, service_id NULL) and SERVICE/WORKER → (user_id NULL, service_id set).

D06 does not specify how SERVICE and WORKER actors map to `service_id` vs `user_id` in `bind_session` calls, nor how service identities are provisioned/authenticated (service tokens vs user JWTs). D07 passes `ctx.user_id` unconditionally (see D1-CRIT-01 / D1-PER-02).

**Evidence:** D06 §1.2 lines 34–38; C04 §3.1 lines 121–125; C09 §4.1 lines 370–377.

**Architectural impact:** SERVICE/WORKER actors would be bound with a `user_id` set, violating C09 attribution and the audit `ck_audit_actor_attribution` constraint. Service identity provisioning is undefined.

**Required correction:** Specify service identity provisioning (service JWT or API key), map SERVICE/WORKER to `user_id=NULL, service_id=<identity>`, USER to `user_id=<user>, service_id=NULL` in `bind_session` calls.

**Acceptance criteria:** Actor→bind_session parameter mapping documented for all three actor types; service identity provisioning specified; C09 attribution constraint respected.

---

### Finding D1-SEC-03 (Medium) — RBAC permission checks at application layer; no statement that RLS is the ultimate guard

D06 §3 places permission checks at the Application Service layer via `@require_permissions(...)`. C04 §4.4 states RLS cannot validate entitlement to the claimed tenant — authorization is middleware work. D06 does not state that RLS is the *data-access* guard while RBAC is the *operation* guard, nor that both are required (defense in depth).

**Evidence:** D06 §3 lines 50–60; C04 §4.4 limits table; C15 §11 assumption 2.

**Architectural impact:** Without a clear division of responsibility, implementation may rely solely on RBAC (application layer) for data access, bypassing RLS, or solely on RLS (which cannot check entitlement), allowing unauthorized operations.

**Required correction:** Document the division: RBAC gates operations (may the actor perform this action?), RLS gates data access (may the actor see this tenant's rows?). Both required; neither sufficient alone.

**Acceptance criteria:** RBAC vs RLS responsibility split documented; defense-in-depth stated.

---

### Finding D1-SEC-04 (Low) — Secret management referenced but not specified

D06 §2 states external integration tokens are encrypted with AES-256-GCM using "tenant-derived encryption keys." No key management service, key derivation, key rotation, or key storage contract is specified. C11 §4 covers field encryption for API secrets but D06 does not reference C11's key management contract.

**Evidence:** D06 §2 lines 43–45; C11 §4 (field encryption).

**Architectural impact:** Encryption without a key management contract is incomplete — key derivation, storage, and rotation are unspecified.

**Required correction:** Reference C11 §4 key management contract; specify key derivation, storage, rotation.

**Acceptance criteria:** Key management contract referenced from C11; key derivation/rotation specified.

---

### Finding D1-SEC-05 (Low) — EdDSA/RS256 JWT algorithm agility not specified

D06 §1.1 states tokens are "signed using asymmetric EdDSA (or RS256)." The "or" indicates algorithm agility is unresolved. No key rotation, JWKS endpoint, or algorithm pinning is specified.

**Evidence:** D06 §1.1 lines 17–32.

**Architectural impact:** Unresolved algorithm choice creates implementation ambiguity for token verification.

**Required correction:** Pin the JWT signing algorithm (EdDSA or RS256) and specify JWKS/key rotation.

**Acceptance criteria:** Single JWT algorithm specified; key rotation mechanism stated.

---

## 4. Findings — AI Orchestration

### Finding D1-AI-01 (High) — L-001..L-007 legal gates not integrated into the AI Gateway

D10 §3 defines G1–G5 gates (client communication, legal/signature, deal stage, financial/ledger, compliance override). D10 §2 marks L5 as "Prohibited for Legal/Financial." D02 §2.10 and §2.16 mark D10 (regulatory) and D16 (compliance) domains as "SUBJECT TO LEGAL GATES L-001..L-007. Autonomous execution strictly prohibited."

However, D10's AI Gateway (`AIGateway.execute_tool`) does not include a legal-signoff gate that blocks L3/L4 execution of regulatory-adjacent tools until legal sign-off (L-001..L-007). C14 (Package C) keeps L-001..L-007 closed: "no autonomous D10/D16 action until legal sign-off."

**Evidence:** D10 §2–§4; D02 §2.10, §2.16; Package C C14 (L-001..L-007 legal gates closed).

**Architectural impact:** AI agents could autonomously execute regulatory-adjacent or compliance-gated operations without the mandated legal sign-off, violating ADR-P0.6-C-008 and C14.

**Required correction:** Add a legal-signoff precondition to the AI Gateway for D10/D16 domain tools; L-001..L-007 gates block autonomous execution until legal sign-off recorded.

**Acceptance criteria:** AI Gateway checks L-001..L-007 legal sign-off before executing regulatory/compliance tools; legal sign-off recorded in audit.

---

### Finding D1-AI-02 (Medium) — AI vs human identity separation in audit not specified

D10 AI Gateway logs gating to audit (`ActionGatedAuditEntry`) but does not show how AI actor identity (`SERVICE`) is kept distinct from human identity (`USER`) in C09 `audit_records` attribution (`actor_user_id` vs `actor_service_id`, `ck_audit_actor_attribution`).

**Evidence:** D10 §5 `AIGateway.execute_tool` lines 108–130; C09 §4.1 `ck_audit_actor_attribution`; C04 §3.1 `app.current_user_id`/`app.current_actor_type`.

**Architectural impact:** AI actions could be attributed to a human user (incorrect attribution) or fail the attribution CHECK, breaking the audit trail and RP-013 human accountability.

**Required correction:** Specify that AI agent actions bind with `actor_type='SERVICE'`, `user_id=NULL`, `service_id=<agent_session_id>`; human actions bind with `actor_type='USER'`, `user_id=<human>`, `service_id=NULL`.

**Acceptance criteria:** AI vs human identity separation documented in audit attribution; `ck_audit_actor_attribution` respected for both.

---

### Finding D1-AI-03 (Medium) — Prohibited L5 operations not enumerated with enforcement points

D10 §2 marks L5 as "Prohibited" and "Never permitted for signing, payment, or deal progression." ADR-P0.6-A-008 enumerates prohibited AI actions: money movement, legal judgments, regulatory filings, notarization, externally consequential acts without human authorization.

D10 does not specify *where* in the code path L5 prohibition is enforced (AI Gateway tool metadata? domain invariants? repository protocols?) nor how a tool is classified L5 vs L4.

**Evidence:** D10 §2 table lines 47–54; ADR-P0.6-A-008; ADR-P0.6-B-005.

**Architectural impact:** Without an enforcement point and classification mechanism, L5 prohibition is documentation-only and can be bypassed in implementation.

**Required correction:** Specify L5 enforcement point (AI Gateway tool-metadata classification + runtime rejection) and the prohibited-operations list.

**Acceptance criteria:** L5 prohibited-operations list enumerated; enforcement point in AI Gateway specified; L5 tool calls rejected at the Gateway before domain execution.

---

### Finding D1-AI-04 (Low) — Human accountability / approval audit trail not fully specified

D10 §4 shows `AgentActionApproval` created with status PENDING, then APPROVED by human. D10 does not specify that approval grants are written to the immutable audit trail (C09) with the human approver's identity, nor that rejection is audited.

**Evidence:** D10 §4 sequence diagram lines 89–95; C09 §3 mandatory audit event catalog (AI.APPROVAL_REQUESTED, AI.APPROVAL_GRANTED).

**Architectural impact:** Human approval decisions may not be immutably audited, breaking RP-013 human accountability.

**Required correction:** Specify that G1–G5 grant/reject decisions are recorded as immutable audit entries with approver identity.

**Acceptance criteria:** Approval grant/reject audit entries specified; approver identity captured; immutability per C09.

---

## 5. Evidence

| Source | Location | What it establishes |
|--------|----------|---------------------|
| D06 §1–3 | `D06_AUTH_AND_SECURITY_INTEGRATION.md` | JWT claims, Argon2id, RBAC, actor taxonomy |
| D05 §2.1 | `D05_API_ARCHITECTURE_AND_CONTRACTS.md:72-88` | get_tenant_context, X-Tenant-ID client override |
| D10 §1–5 | `D10_AI_ORCHESTRATION_AND_AUTONOMY_GATES.md` | L0–L5, G1–G5, AI Gateway, enforcement contract |
| C04 §3.1, §4.4, §15 | Package C C04 | actor settings, RLS limits, residual assumptions |
| C04 §8.2, §10 | Package C C04 | publisher path, role matrix, NOBYPASSRLS |
| C11 §2–4 | Package C C11 | field encryption, Argon2id, roles |
| C09 §4.1 | Package C C09 | ck_audit_actor_attribution |
| Package A ADR-P0.6-A-003/008 | ARCHITECTURE_DECISIONS.json | hybrid AI autonomy, prohibited AI actions |
| Package B ADR-P0.6-B-005/008 | ARCHITECTURE_DECISIONS.json | L0-L5 at domain level, financial obligation ≠ payment execution |
| C14 | Package C C14 | L-001..L-007 legal gates closed |

---

## 6. Verdict on Security and AI

**FAIL (Conditional on Critical/High fixes).** The security and AI design has correct structural elements (JWT, Argon2id, RBAC, actor taxonomy, L0–L5, G1–G5) but fails on:

- **High:** Client-supplied `X-Tenant-ID` tenant-isolation bypass (D1-SEC-01).
- **High:** L-001..L-007 legal gates not integrated into AI Gateway (D1-AI-01).
- **Medium:** Actor taxonomy → bind_session mapping undefined (D1-SEC-02); AI vs human identity separation in audit not specified (D1-AI-02); L5 prohibition enforcement point unspecified (D1-AI-03).
- **Low:** Secret key management unspecified (D1-SEC-04); JWT algorithm agility unresolved (D1-SEC-05); approval audit trail incomplete (D1-AI-04).

D2 implementation must not begin on the security or AI layer until D1-SEC-01 and D1-AI-01 are corrected and Package C is owner-approved. No database runtime behavior was verified.
