# C18 — Invariant Enforcement Matrix (71/71)

**Package:** P0.6-C — Database Architecture  
**Package ID:** `pkg-database-002`  
**Artifact:** C18 (new in R1)  
**Phase:** P0.6-C  
**Status:** PROPOSED — SPECIFIED, NOT EXECUTION-VERIFIED  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Purpose and method

B05 defines 71 invariants (INV-001 … INV-071). The pre-R1 package referenced only 14 of them, while C16 claimed all 71 were mapped (finding PC-PI-02 / PC-TH-02). This artifact closes that gap: every invariant below has **exactly one** primary enforcement classification, a concrete mechanism, and a verification method.

Classification vocabulary (each invariant gets exactly one):

| Class | Meaning |
|---|---|
| `DATABASE_ENFORCED` | Expressible and enforced by PostgreSQL: PK/FK/NOT NULL, UNIQUE (incl. partial), CHECK, triggers, RLS. |
| `APPLICATION_ENFORCED` | Requires service-layer logic that no declarative constraint can express (determinism, gates, authorization, flag evaluation). The database stores the state that makes the rule checkable. |
| `CROSS_DOMAIN_OR_PROCESS_ENFORCED` | Requires an event-driven saga across aggregates; enforced by the outbox + consumer projection, never by a distributed transaction. |
| `LEGAL_SPECIALIST_VALIDATION_REQUIRED` | The invariant cannot be finalised until L-001…L-007 legal validation returns. |

**Counts (verified by script over this table):** DATABASE_ENFORCED 60 · APPLICATION_ENFORCED 7 · CROSS_DOMAIN_OR_PROCESS_ENFORCED 4 · LEGAL_SPECIALIST_VALIDATION_REQUIRED 0 · **total 71**.

### 1.1 Why no invariant is classified LEGAL_SPECIALIST_VALIDATION_REQUIRED

The L-001…L-007 gates constrain the *implementation of D10/D16 regulatory rules* (statutory thresholds, retention periods, localisation), not the invariants themselves — every invariant is expressible as a structural or process rule regardless of what the lawyer concludes. Invariants whose *parameters* depend on legal input carry a legal-dependency annotation in the last column instead. This is deliberate: it keeps 71/71 enforceable today while preserving the legal gate where it belongs.

---

## 2. Matrix

| INV | Statement | Aggregate | Primary class | Enforcement mechanism | Verification method | Legal dep. |
|---|---|---|---|---|---|---|
| **INV-001** | A user account exists independently of any organization membership. | A-1 | `DATABASE_ENFORCED` | public.users is a root table with no organization FK; membership lives in app.memberships (user_id FK NOT NULL) | SQL: every app.memberships.user_id resolves to public.users; no org column on users | — |
| **INV-002** | A user has exactly one active credential set at a time. | A-1 | `DATABASE_ENFORCED` | partial unique index uq_user_credentials_active ON public.user_credentials(user_id) WHERE status = 'ACTIVE' AND deleted_at IS NULL | SQL: second ACTIVE credential for one user raises 23505 | — |
| **INV-003** | MFA devices are tied to exactly one user. | A-1 | `DATABASE_ENFORCED` | public.user_mfa_devices.user_id NOT NULL FK RESTRICT + UNIQUE(device_fingerprint) | SQL: cross-user device insert raises 23505/23503 | — |
| **INV-004** | A session belongs to exactly one user. | A-1 | `DATABASE_ENFORCED` | public.user_sessions.user_id NOT NULL FK RESTRICT | SQL: session without user raises 23502 | — |
| **INV-005** | An organization maps to exactly one tenant for data isolation. | A-2 | `DATABASE_ENFORCED` | app.organizations.tenant_id UUID NOT NULL UNIQUE REFERENCES public.tenants | SQL: two organizations sharing tenant_id raises 23505 | — |
| **INV-006** | A team belongs to exactly one organization. | A-2 | `DATABASE_ENFORCED` | app.teams.organization_id UUID NOT NULL FK RESTRICT | SQL: team without organization raises 23502 | — |
| **INV-007** | Team membership implies organization membership. | A-2 | `DATABASE_ENFORCED` | trigger app.fn_require_team_member_membership: team membership requires an organization membership row for the same (organization_id,user_id) | SQL: team member without org membership raises 23514 | — |
| **INV-008** | A user can belong to multiple organizations simultaneously. | A-2 | `DATABASE_ENFORCED` | no UNIQUE(user_id) on app.memberships — multiple organizations permitted by design | SQL: two memberships for one user in different orgs both insert | — |
| **INV-009** | Each membership has exactly one role within its organization. | A-2 | `DATABASE_ENFORCED` | UNIQUE(organization_id, user_id) on app.memberships with a single role column | SQL: second membership row for same pair raises 23505 | — |
| **INV-010** | A relationship is between exactly one user (agent) and one client/counterparty. | A-6 | `DATABASE_ENFORCED` | app.relationships.agent_user_id NOT NULL FK and client_id NOT NULL FK, one row per relationship | SQL: relationship with NULL agent/client raises 23502 | — |
| **INV-011** | Relationship ownership is exclusive within an organization (one owning agent). | A-6 | `DATABASE_ENFORCED` | partial unique index uq_relationship_active_owner ON app.relationships(tenant_id, client_id) WHERE status = 'ACTIVE' AND deleted_at IS NULL | SQL: second active owner for one client raises 23505 | — |
| **INV-012** | An interaction belongs to exactly one relationship. | A-6 | `DATABASE_ENFORCED` | app.interactions.relationship_id NOT NULL FK RESTRICT | SQL: orphan interaction raises 23503 | — |
| **INV-013** | A client is owned by exactly one organization or user. | A-4 | `DATABASE_ENFORCED` | app.clients owner columns NOT NULL + CHECK (owner_type IN ('ORGANIZATION','USER')) + app.business_ownership row (Unique (owned_record_type, owned_record_id) WHERE current) | SQL: client without ownership raises 23502/23514 | — |
| **INV-014** | A counterparty is owned by exactly one organization or user. | A-5 | `DATABASE_ENFORCED` | same pattern on app.counterparties | SQL: counterparty without ownership raises 23502/23514 | — |
| **INV-015** | A client has exactly one qualification status at a time. | A-4 | `DATABASE_ENFORCED` | app.clients.qualification_status is a single NOT NULL column with CHECK enum | SQL: NULL or out-of-enum status raises 23502/23514 | — |
| **INV-016** | A client can have multiple party roles across different deals. | A-4 | `DATABASE_ENFORCED` | app.deal_parties has no uniqueness on client_id — multiple party roles across deals permitted | SQL: same client in two deals inserts cleanly | — |
| **INV-017** | A property has exactly one cadastral reference (where applicable in Russia). | A-7 | `DATABASE_ENFORCED` | partial unique index uq_properties_cadastral ON app.properties(cadastral_number) WHERE cadastral_number IS NOT NULL AND deleted_at IS NULL | SQL: duplicate cadastral raises 23505 | — |
| **INV-018** | A property is owned by exactly one organization or user. | A-7 | `DATABASE_ENFORCED` | app.properties ownership NOT NULL + CHECK + business_ownership row | SQL: unowned property raises 23502 | — |
| **INV-019** | A property has exactly one status at a time. | A-7 | `DATABASE_ENFORCED` | app.properties.status single NOT NULL column with CHECK enum | SQL: out-of-enum status raises 23514 | — |
| **INV-020** | A listing references exactly one property. | A-7 | `DATABASE_ENFORCED` | app.listings.property_id NOT NULL FK RESTRICT | SQL: listing without property raises 23502 | — |
| **INV-021** | A property can have multiple listings but only one active listing per market channel. | A-7 | `DATABASE_ENFORCED` | partial unique index uq_property_channel_active_listing ON app.listings(property_id, listing_type) WHERE status = 'PUBLISHED' AND deleted_at IS NULL | SQL: second PUBLISHED listing per channel raises 23505 | — |
| **INV-022** | A deal has exactly one lifecycle stage at a time. | A-8 | `DATABASE_ENFORCED` | app.deals.deal_stage single NOT NULL column with CHECK enum | SQL: out-of-enum stage raises 23514 | — |
| **INV-023** | A deal requires at least one client party and one property reference. | A-8 | `DATABASE_ENFORCED` | deferred constraint trigger app.fn_verify_deal_completeness_proof: deal requires property_id NOT NULL and >= 1 client party at COMMIT | SQL: deal with zero client parties fails at COMMIT with 23514 | — |
| **INV-024** | Deal stage transitions follow the defined state machine (B06). | A-8 | `DATABASE_ENFORCED` | trigger app.fn_deal_stage_transition validates NEW.deal_stage against app.deal_stage_transitions(from_stage,to_stage) reference table | SQL: illegal transition raises 23514 | — |
| **INV-025** | Deal completion requires all preconditions: documents verified, compliance cleared, financial intent recorded. | A-8 | `CROSS_DOMAIN_OR_PROCESS_ENFORCED` | saga across D6/D7/D16/D9: DocumentAccepted + ComplianceResultRecorded + FinancialIntentPosted events consumed by a deal-completion process; deal row is only advanced after all three are projected | Process test: complete a deal missing one precondition and assert it stays in the prior stage | — |
| **INV-026** | A deal has exactly one deal state at any time. | A-8 | `DATABASE_ENFORCED` | app.deals.deal_state single NOT NULL column | SQL: NULL/ambiguous state rejected | — |
| **INV-027** | A document has exactly one lifecycle state at a time. | A-9 | `DATABASE_ENFORCED` | app.documents.lifecycle_state single NOT NULL column with CHECK enum | SQL: out-of-enum state raises 23514 | — |
| **INV-028** | Document lifecycle transitions follow the defined state machine. | A-9 | `DATABASE_ENFORCED` | trigger app.fn_document_lifecycle_transition against app.document_lifecycle_transitions | SQL: illegal transition raises 23514 | — |
| **INV-029** | Document versions are immutable; new versions create new version records. | A-9 | `DATABASE_ENFORCED` | trigger app.fn_document_versions_immutable rejects UPDATE/DELETE on app.document_versions + REVOKE UPDATE,DELETE from app_runtime | SQL: UPDATE on a version raises 42501/trigger exception | — |
| **INV-030** | A document is owned by exactly one organization or user. | A-9 | `DATABASE_ENFORCED` | app.documents ownership NOT NULL + CHECK | SQL: unowned document raises 23502 | — |
| **INV-031** | Extracted data always references exactly one source document and version. | A-10 | `DATABASE_ENFORCED` | app.extracted_data_records.document_id and document_version_id both NOT NULL FK RESTRICT (cross-aggregate, ADR-P0.6-B-007) | SQL: extraction without document/version raises 23502/23503 | — |
| **INV-032** | Low-confidence extraction requires human review before approval. | A-10 | `DATABASE_ENFORCED` | trigger app.fn_enforce_extraction_verification_invariants: status APPROVED with confidence_score < 0.85 requires reviewer_user_id NOT NULL | SQL: low-confidence approval without reviewer raises 23514 | — |
| **INV-033** | Verification status transitions: pending → approved | A-10 | `DATABASE_ENFORCED` | same trigger rejects any transition out of APPROVED and any non-PENDING->APPROVED/REJECTED path | SQL: APPROVED->PENDING raises 23514 | — |
| **INV-034** | All ledger entries are tenant-scoped. | A-12 | `DATABASE_ENFORCED` | app.ledger_entries.tenant_id NOT NULL + RLS tenant_isolation_allow/hard | SQL: insert without tenant raises 23502; cross-tenant select returns nothing | — |
| **INV-035** | Posting rules are deterministic: same input → same ledger entries. | A-12 | `APPLICATION_ENFORCED` | deterministic posting engine: same FinancialIntent payload + same rule version must emit byte-identical posting legs; enforced by the posting service in Package D against a stored rule version | Replay test: post the same intent twice with the same rule version and diff the resulting legs | — |
| **INV-036** | A financial intent must be approved before it can be posted as a ledger entry. | A-11 | `DATABASE_ENFORCED` | trigger app.fn_require_approved_intent on app.ledger_entries: referenced financial_intent must have status = 'APPROVED' | SQL: posting an unapproved intent raises 23514 | — |
| **INV-037** | A posted financial intent creates exactly one ledger entry. | A-11 | `DATABASE_ENFORCED` | partial unique index uq_ledger_intent_posting ON app.ledger_entries(financial_intent_id) WHERE is_reversal = false AND financial_intent_id IS NOT NULL | SQL: second posting of the same intent raises 23505 | — |
| **INV-038** | A posted ledger entry is immutable; reversal creates a new correcting entry (not deletion). | A-12 | `DATABASE_ENFORCED` | trigger app.fn_prevent_ledger_mutation (BEFORE UPDATE OR DELETE) + REVOKE UPDATE,DELETE on app.ledger_entries and app.posting_legs from app_runtime | SQL: UPDATE/REVOKE path both fail (42501 or trigger exception) | — |
| **INV-039** | A tax regime belongs to exactly one organization/tenant. | A-13 | `DATABASE_ENFORCED` | app.tax_regimes.tenant_id and organization_id both NOT NULL FK | SQL: un-scoped regime raises 23502 | — |
| **INV-040** | An organization has one active tax regime at a time. | A-13 | `DATABASE_ENFORCED` | partial unique index uq_active_org_tax_regime ON app.tax_regimes(organization_id) WHERE is_active = true AND deleted_at IS NULL | SQL: second active regime raises 23505 | — |
| **INV-041** | Compliance check results are advisory, not legal conclusions. | A-14 | `DATABASE_ENFORCED` | app.compliance_check_results.is_advisory BOOLEAN NOT NULL DEFAULT true with CHECK (is_advisory = true) | SQL: inserting is_advisory = false raises 23514 | L-002, L-003 |
| **INV-042** | Regulatory reporting requires human review before submission (L5 human-only). | A-14 | `APPLICATION_ENFORCED` | L5 gate: regulatory submission actions are outside the AI action catalogue and require an explicit human-triggered job; no autonomy level permits them (ADR-P0.6-A-008) | Negative test: attempt to register a submission action type and assert rejection | L-002, L-005 |
| **INV-043** | A process definition has at least one stage. | A-16 | `DATABASE_ENFORCED` | deferred constraint trigger app.fn_require_process_stage: >= 1 app.stage_definitions row per process at COMMIT | SQL: process without stage fails at COMMIT | — |
| **INV-044** | An SLA definition is associated with a process stage. | A-16 | `DATABASE_ENFORCED` | app.sla_definitions.stage_id NOT NULL FK RESTRICT | SQL: SLA without stage raises 23503 | — |
| **INV-045** | Automation rules are deterministic and rule-based (not AI-driven). | A-18 | `DATABASE_ENFORCED` | app.automation_rules.rule_type CHECK enum excludes AI model invocation; determinism enforced by rule engine (APP layer) but the AI case is blocked by the enum | SQL: rule_type = 'AI_MODEL' raises 23514 | — |
| **INV-046** | Automation is feature-flagged; inactive when flags are OFF. | A-18 | `APPLICATION_ENFORCED` | feature-flag gate in the automation dispatcher: rule evaluation short-circuits to no-op when the owning flag is OFF (drives from app.feature_flags) | Process test: disable flag and assert zero executions logged | — |
| **INV-047** | Automation actions respect tenant boundaries. | A-18 | `DATABASE_ENFORCED` | app.automation_rules.tenant_id NOT NULL + RLS; execution context bound to tenant | SQL: cross-tenant rule read returns nothing | — |
| **INV-048** | Every AI action has an assigned autonomy level (L0–L5). | A-19 | `DATABASE_ENFORCED` | app.ai_actions.autonomy_level CHECK (autonomy_level IN ('L0','L1','L2','L3','L4','L5')) NOT NULL | SQL: unlevelled action raises 23502/23514 | — |
| **INV-049** | L5 actions are prohibited for AI (money movement, legal judgments, regulatory filings, notarization). | A-19 | `DATABASE_ENFORCED` | CHECK constraint app.fn_forbid_l5_actions: autonomy_level = 'L5' rejected for action_type NOT IN (whitelisted non-consequential types) | SQL: L5 money-movement action raises 23514 | L-002 |
| **INV-050** | Every consequential AI action requires human approval before or after execution. | A-19 | `CROSS_DOMAIN_OR_PROCESS_ENFORCED` | approval-gate saga: AIActionProposed -> app.ai_approval_gates row -> human decision event -> AIActionApproved; execution only after the approved event is projected | Process test: execute without an approval row and assert refusal | — |
| **INV-051** | Every AI action is auditable and attributable to user/organization. | A-19 | `DATABASE_ENFORCED` | app.ai_actions actor columns NOT NULL (actor_user_id or actor_channel) + audit trigger coverage | SQL: unattributed AI action raises 23502 | — |
| **INV-052** | AI context is scoped to the user's current workspace/organization/tenant. | A-19 | `DATABASE_ENFORCED` | app.ai_actions workspace_id and tenant_id NOT NULL + RLS; context resolution from session | SQL: action referencing another tenant raises 23514 via composite FK | — |
| **INV-053** | AI does not receive implicit domain authority merely because it can execute a technical operation. | A-19 | `APPLICATION_ENFORCED` | authorization policy layer: technical ability is never treated as authority; every AI action resolves an explicit grant (Package D authz) | Negative test: AI agent with execute capability but no domain grant is refused | — |
| **INV-054** | Knowledge is scoped to exactly one organization/tenant. | A-21 | `DATABASE_ENFORCED` | app.knowledge_articles.tenant_id NOT NULL + RLS | SQL: cross-tenant article read returns nothing | — |
| **INV-055** | Document-to-knowledge sync is event-driven (via S8). | A-21 | `CROSS_DOMAIN_OR_PROCESS_ENFORCED` | document/knowledge sync is event-driven: DocumentAccepted / ExtractionApproved events consumed by the knowledge projector; no direct write path | Process test: create knowledge without an event and assert no projection occurs | — |
| **INV-056** | Knowledge revisions are tracked and immutable. | A-21 | `DATABASE_ENFORCED` | trigger app.fn_knowledge_revisions_immutable on app.knowledge_revisions (no UPDATE/DELETE) | SQL: revision update raises trigger exception | — |
| **INV-057** | All analytics are tenant-scoped. | A-22 | `DATABASE_ENFORCED` | app.metrics.tenant_id NOT NULL + RLS | SQL: cross-tenant metric read returns nothing | — |
| **INV-058** | Metric computation is deterministic given the same input data. | A-22 | `APPLICATION_ENFORCED` | metric computation is a pure function of (definition, input snapshot); snapshot id recorded with each metric row for replay | Replay test: recompute from stored snapshot id and diff | — |
| **INV-059** | Risk scores are advisory, not legal conclusions. | A-15 | `DATABASE_ENFORCED` | app.risk_scores.is_advisory CHECK (is_advisory = true) | SQL: is_advisory = false raises 23514 | L-001, L-002 |
| **INV-060** | Compliance results require human (compliance officer) review before acting. | A-14 | `CROSS_DOMAIN_OR_PROCESS_ENFORCED` | compliance review gate: ComplianceResultRecorded -> human compliance officer review event -> downstream action only after review | Process test: act on an unreviewed result and assert refusal | L-002 |
| **INV-061** | Risk scoring is deterministic given the same inputs. | A-15 | `APPLICATION_ENFORCED` | risk scoring is a deterministic function of stored inputs and rule version; rule version recorded per score | Replay test: recompute with same rule version and diff | — |
| **INV-062** | Notifications are scoped to the recipient's tenant/organization. | A-23 | `DATABASE_ENFORCED` | app.notifications.tenant_id NOT NULL + RLS | SQL: cross-tenant notification read returns nothing | — |
| **INV-063** | Delivery status is tracked for every notification. | A-23 | `DATABASE_ENFORCED` | app.notifications.delivery_status NOT NULL with CHECK enum and NOT NULL updated_at on transition | SQL: notification without status raises 23502 | — |
| **INV-064** | A task has exactly one assignee (owner) and one status at a time. | A-24 | `DATABASE_ENFORCED` | app.tasks.assignee_user_id NOT NULL and status NOT NULL single column | SQL: multi-assignee/unstated status rejected | — |
| **INV-065** | Task status follows the defined lifecycle. | A-24 | `DATABASE_ENFORCED` | trigger app.fn_task_status_transition against app.task_status_transitions | SQL: illegal transition raises 23514 | — |
| **INV-066** | Tasks are scoped to tenant/organization. | A-24 | `DATABASE_ENFORCED` | app.tasks.tenant_id NOT NULL + RLS | SQL: cross-tenant task read returns nothing | — |
| **INV-067** | Integration credentials are tenant-scoped. | A-25 | `DATABASE_ENFORCED` | app.integration_adapters.tenant_id NOT NULL + RLS + credentials_encrypted BYTEA NOT NULL | SQL: cross-tenant credential read returns nothing | — |
| **INV-068** | External data is treated as untrusted until validated. | A-25 | `APPLICATION_ENFORCED` | untrusted-until-validated state machine: external payloads land with validation_state = 'UNTRUSTED' and only a validator may advance to 'VALIDATED'; DB stores the state | Process test: read unvalidated payload into a domain table and assert refusal | — |
| **INV-069** | Feature flags are per-organization. | A-26 | `DATABASE_ENFORCED` | UNIQUE(organization_id, flag_key) on app.feature_flags | SQL: duplicate flag per organization raises 23505 | — |
| **INV-070** | Audit records are immutable once written. | A-27 | `DATABASE_ENFORCED` | trigger audit.fn_prevent_audit_tampering (BEFORE UPDATE OR DELETE) + app_runtime has INSERT/SELECT only on audit | SQL: audit UPDATE raises trigger exception / 42501 | — |
| **INV-071** | Every audit record references a tenant (or platform-level for cross-tenant admin actions). | A-27 | `DATABASE_ENFORCED` | audit.audit_records.tenant_id NOT NULL with the platform tenant as the explicit value for cross-tenant admin actions | SQL: audit insert without tenant raises 23502 | — |

---

## 3. Aggregate distribution

| Aggregate | Invariants |
|---|---|
| A-1 | 4 |
| A-2 | 5 |
| A-4 | 3 |
| A-5 | 1 |
| A-6 | 3 |
| A-7 | 5 |
| A-8 | 5 |
| A-9 | 4 |
| A-10 | 3 |
| A-11 | 2 |
| A-12 | 3 |
| A-13 | 2 |
| A-14 | 3 |
| A-15 | 2 |
| A-16 | 2 |
| A-18 | 3 |
| A-19 | 6 |
| A-21 | 3 |
| A-22 | 2 |
| A-23 | 2 |
| A-24 | 3 |
| A-25 | 2 |
| A-26 | 1 |
| A-27 | 2 |
| **Total** | **71** |

---

## 4. Honest status statement

Every row above is **SPECIFIED**, not **EXECUTION_VERIFIED**. No database has been created and no constraint has been exercised. The verification column names the test that must be executed in the second-review evidence pass; until that pass runs, these are claims about intended behaviour.

## R1 Changes

New artifact created in R1 to close **PC-PI-02** and **PC-TH-02** (57 of 71 invariants previously untraced). C16 must reference this matrix rather than restating a count.

