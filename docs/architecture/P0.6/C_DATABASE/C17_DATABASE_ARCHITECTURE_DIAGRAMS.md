# C17 — Database Architecture Diagrams

**Package:** P0.6-C — Database Architecture  
**Artifact:** C17  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — DOCUMENTED (diagrams), NOT EXECUTION-VERIFIED  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x  
**R1 Remediation:** 2026-11-22 — see R1_REMEDIATION_REPORT.md

---

## 1. Overview & Diagram Catalog

This document contains eight authoritative Mermaid diagrams visualizing the physical database architecture of REALTOROS. Each diagram exists twice: as a standalone `.mmd` source file in this directory, and as an embedded block in this document (§3–§10).

Diagrams 1–6 are the pre-existing set: 1, 3, 5 and 6 are carried over unchanged, while 2 and 4 were corrected to post-R1 semantics because they drew mechanisms the R1 remediation replaced (§4 and §6 state what changed and why). Diagram 7 and Diagram 8 are new: the existing set did not cover the corrected RLS policy pair (PC-TS-01) or the outbox lease/dedup/sequence machinery the consumer contract depends on (PC-TH-06).

| # | Diagram | Mermaid directive | Editable source | Section |
|---|---|---|---|---|
| 1 | PostgreSQL Cluster & Namespace Topology | `flowchart TD` | `diagram-01-cluster-namespace-topology.mmd` | §3 |
| 2 | Multi-Tenancy Session Prologue & RLS Isolation Flow | `sequenceDiagram` | `diagram-02-rls-isolation-flow.mmd` | §4 |
| 3 | Core Entity-Relationship Diagram | `erDiagram` | `diagram-03-core-entity-relationship.mmd` | §5 |
| 4 | Transactional Outbox — Producer Atomicity | `sequenceDiagram` | `diagram-04-transactional-outbox.mmd` | §6 |
| 5 | Extracted Data Hybrid Storage Architecture | `flowchart LR` | `diagram-05-hybrid-extracted-storage.mmd` | §7 |
| 6 | Double-Entry Ledger Immutability & Balance Verification | `flowchart TD` | `diagram-06-ledger-immutability.mmd` | §8 |
| 7 | RLS Policy Pair — permissive grant + restrictive hardening | `flowchart TD` | `diagram-07-rls-policy-pair.mmd` | §9 |
| 8 | Outbox Lease, Dedup and Per-Aggregate Sequence Flow | `flowchart TD` | `diagram-08-outbox-lease-dedup-sequence.mmd` | §10 |

---

## 2. Editorial contract (read before editing)

1. **The `.mmd` file is the source of truth.** Edit the `.mmd`, then re-paste its full contents into the matching section here. Not the reverse.
2. **The embedded blocks are byte-identical to their files, `%%` header comments included.** Mermaid ignores `%%` comments, so this costs nothing and makes the copy verifiable: for any diagram, the text between the fence lines must equal the file exactly.
3. **A disagreement is a defect in this document.** If a block here and its `.mmd` differ, the `.mmd` is authoritative and the block is stale. Do not "reconcile" by editing the `.mmd` down to the block.
4. **A diagram is an illustration, never evidence.** Status is `DOCUMENTED` per `C12 §2.1`. No diagram in this set asserts that the behaviour it draws has been observed on a PostgreSQL instance; nothing in Package C was executed as of R1. Where a diagram states an expected outcome (e.g. `42501`), that outcome is **specified**, and the test that would prove it lives in `C12` (T2.x).
5. **Naming follows Packages A and B:** `diagram-NN-<slug>.mmd`, lowercase slug, no spaces. Package C previously shipped zero `.mmd` files (PC-TH-10), which broke the convention shared with `A_PRODUCT_PLATFORM/` and `B_DOMAIN/`.
6. **Rendering** (any Mermaid CLI, not vendored in this repository):
   ```
   mmdc -i diagram-03-core-entity-relationship.mmd -o diagram-03.svg
   ```
   Rendered images are build artefacts and are not committed; the `.mmd` text is the deliverable.

---


## 3. Diagram 1: Cluster & Namespace Topology

**Editable source:** `diagram-01-cluster-namespace-topology.mmd`

Four schemas in one cluster, and what lives in each: `public` holds the global identity and tenancy plane (`users`, `tenants`, `tenant_configurations`), `app` holds the tenant-scoped business tables with RLS forced, `outbox` holds the partitioned event log plus the dead-letter archive, `audit` holds the partitioned tamper-proof audit log.

The `Tenants --> AppSchema` edge is the isolation boundary: a tenant is the unit every policy in `C04` is keyed on. The two dotted/solid edges into `outbox_events` and `audit_records` are the only two cross-schema write paths a business transaction has.

**What it does not show:** per-table column detail (that is `C03` §7), policy text (that is `C04`), or partitioning cadence (outbox monthly, audit quarterly — stated in the labels only).

```mermaid
%% Diagram: Cluster & Namespace Topology
%% Source of truth for C17 §2 — edit this file, then paste the block into C17.
%% Render: mmdc -i diagram-01-cluster-namespace-topology.mmd -o diagram-01.svg

flowchart TD
    subgraph Cluster["PostgreSQL 17 Database Cluster (realtoros)"]
        subgraph PublicSchema["Schema: public (Platform & Global Identity)"]
            Users["users\n(Global platform accounts)"]
            UserCreds["user_credentials\n(Argon2id hashes)"]
            Tenants["tenants\n(Agency & Solo Realtor Tenants)"]
            TenantConfig["tenant_configurations\n(Quotas & Tiers)"]
            Users --> UserCreds
            Tenants --> TenantConfig
        end

        subgraph AppSchema["Schema: app (Tenant-Scoped Core Domains - RLS FORCED)"]
            Orgs["organizations\n(Agency Tenants)"]
            Clients["clients\n(CRM Contacts)"]
            Properties["properties\n(Real Estate Assets)"]
            Deals["deals\n(Transactions)"]
            Documents["documents\n(D7 Management)"]
            ExtractedData["extracted_data_records\n(D8 Hybrid OCR)"]
            Ledger["ledger_entries\n(D9 Immutable Accounting)"]
            Tasks["tasks\n(D18 Activities)"]
            AIAgents["ai_agents\n(D13 Operations)"]
        end

        subgraph OutboxSchema["Schema: outbox (Reliable Event Bus)"]
            OutboxEvents["outbox_events\n(Range Partitioned Monthly)"]
            DeadLetter["outbox_dead_letter\n(Failed Poison Messages)"]
            OutboxEvents -.->|Max Retries Exceeded| DeadLetter
        end

        subgraph AuditSchema["Schema: audit (Immutable Compliance Log)"]
            AuditRecords["audit_records\n(Range Partitioned Quarterly\nTamper-Proof Trigger)"]
        end
    end

    Tenants -->|1:1 Isolation Boundary| AppSchema
    Deals -->|Outbox Event Emission| OutboxEvents
    AppSchema -->|Audit Change Trigger| AuditRecords
```

---


## 4. Diagram 2: Multi-Tenancy Session Prologue & RLS Isolation Flow

**Editable source:** `diagram-02-rls-isolation-flow.mmd`

The request path end to end: JWT → authentication and membership validation → PgBouncer transaction checkout → `BEGIN` → **`app.bind_session(tenant, user, actor_type)`** → business statement → `COMMIT`.

Two properties carry the whole multi-tenant guarantee and both are drawn explicitly: the three GUCs are transaction-local (`set_config(..., true)`), so the pooled socket returns with no tenant identity; and the policy evaluation is a **pair** — `tenant_isolation_allow` (PERMISSIVE) grants, `tenant_isolation_hard` (RESTRICTIVE) narrows. The final note states the fail-closed outcome: skipping the prologue raises `42501`, it does not return an empty result.

**R1 change:** the pre-R1 version of this diagram evaluated "Restrictive RLS Policy" alone, which is the deny-all defect (PC-TS-01) — the drawing asserted a mechanism that grants nothing. It also showed a bare `set_config` rather than the `bind_session` prologue.

**What it does not show:** WHERE-clause shape of the query, index selection, or the write path (`WITH CHECK`, `42501` on cross-tenant insert — see Diagram 7).

```mermaid
%% Diagram: Multi-Tenancy Session Prologue and RLS Isolation Flow
%% Source of truth for C17 §3 — edit this file, then paste the block into C17.
%% Post-R1 semantics (C04 §3.3, §4.3, §6.1): bind_session prologue, then a
%% permissive grant ANDed with a restrictive hardening policy.
%% Render: mmdc -i diagram-02-rls-isolation-flow.mmd -o diagram-02.svg

sequenceDiagram
    autonumber
    actor Client as Agent Browser / Mobile
    participant API as FastAPI Backend Gateway
    participant Pool as PgBouncer (Transaction Pool)
    participant PG as PostgreSQL 17 Kernel (RLS)
    participant DB as app.deals Table

    Client->>API: HTTP Request (JWT Bearer + Tenant Context Header)
    API->>API: Authenticate user, validate tenant membership (A09/B11)
    API->>Pool: Checkout connection for one transaction
    Pool->>PG: BEGIN;
    API->>PG: SELECT app.bind_session(:tenant_id, :user_id, 'USER');
    Note over PG: Sets app.current_tenant_id / current_user_id / current_actor_type<br/>transaction-local (set_config third arg = true)
    API->>PG: SELECT * FROM app.deals WHERE deal_stage = 'INITIATION';
    PG->>PG: tenant_isolation_allow (PERMISSIVE): tenant_id = app.require_tenant_id()
    PG->>PG: tenant_isolation_hard (RESTRICTIVE): tenant_id IS NOT NULL
    Note over PG: row_is_visible = grant OR-set AND hardening AND-set
    PG->>DB: Index scan on the tenant-leading index
    DB-->>PG: Tenant A rows only
    PG-->>API: Result rows
    API->>Pool: COMMIT;
    Note over Pool,PG: Transaction ends; the three GUCs are discarded automatically.<br/>The pooled socket returns with NO tenant identity.
    API-->>Client: JSON Response (zero cross-tenant leakage)
    Note over API,PG: If bind_session is skipped, the policy expression raises<br/>42501 insufficient_privilege — a loud error, not an empty result.
```

---


## 5. Diagram 3: Core Entity-Relationship Diagram (Major Aggregates)

**Editable source:** `diagram-03-core-entity-relationship.mmd`

The major aggregate relationships with their identity-only cross-aggregate edges. `public.users` and `public.tenants` are the two global roots; everything else is tenant-scoped.

**What it does not show:** all 27 aggregates and all 59 tables. This is the readable core, not the schema. The exhaustive mapping is `C03` §2.3 and the FK catalogue with every `ON DELETE` class is `C03` §5.4. Composite `(tenant_id, <pk>)` foreign keys — which are what actually prevent a cross-tenant child reference, since FK checks bypass RLS — are collapsed to plain `FK` notation here.

```mermaid
%% Diagram: Core Entity-Relationship Diagram (Major Aggregates)
%% Source of truth for C17 §4 — edit this file, then paste the block into C17.
%% Render: mmdc -i diagram-03-core-entity-relationship.mmd -o diagram-03.svg

erDiagram
    public_users ||--o{ app_memberships : "has"
    public_tenants ||--o{ app_organizations : "owns"
    public_tenants ||--o{ app_clients : "scopes"
    public_tenants ||--o{ app_properties : "scopes"
    public_tenants ||--o{ app_deals : "scopes"

    app_organizations ||--o{ app_memberships : "contains"
    app_organizations ||--o{ app_teams : "contains"

    app_properties ||--o{ app_listings : "has"
    app_properties ||--o{ app_cadastral_references : "contains"

    app_deals ||--o{ app_deal_parties : "involves"
    app_deals ||--o{ app_documents : "references"
    app_deals ||--o{ app_financial_intents : "generates"
    app_deals }o--|| app_properties : "targets"

    app_documents ||--o{ app_document_versions : "versions"
    app_documents ||--o{ app_extracted_data_records : "analyzed_by"

    app_extracted_data_records ||--o{ app_extracted_field_items : "contains"

    app_financial_intents ||--o| app_ledger_entries : "posts_to"
    app_ledger_entries ||--o{ app_posting_legs : "balanced_by"

    public_users {
        uuid user_id PK
        varchar email UK
        varchar phone
        varchar first_name
        varchar last_name
        boolean is_active
    }

    app_properties {
        uuid property_id PK
        uuid tenant_id FK
        varchar cadastral_number UK
        varchar property_type
        varchar status
        text address_raw
        numeric total_area
    }

    app_deals {
        uuid deal_id PK
        uuid tenant_id FK
        varchar deal_number UK
        varchar deal_stage
        uuid property_id FK
        uuid lead_agent_id FK
        numeric transaction_price
    }

    app_ledger_entries {
        uuid ledger_entry_id PK
        uuid tenant_id FK
        varchar entry_number UK
        timestamptz entry_date
        text description
        boolean is_reversal
    }

    app_posting_legs {
        uuid leg_id PK
        uuid ledger_entry_id FK
        varchar account_code
        varchar direction
        numeric amount
    }
```

---


## 6. Diagram 4: Transactional Outbox — Producer Atomicity

**Editable source:** `diagram-04-transactional-outbox.mmd`

The producer side of the outbox: aggregate change, dedup row, sequence allocation and event row in **one** transaction, with the event portion as a single `WITH ... INSERT ... SELECT` statement so that an empty dedup result propagates and writes nothing.

The dispatcher half shows the post-R1 shape: `outbox.claim_batch()` / `outbox.mark_published()` — `SECURITY DEFINER` functions owned by the `NOLOGIN` `outbox_definer` role — invoked by `outbox_publisher`, which holds **no table privileges** and never reads `app.*`. The pre-R1 version showed the worker issuing raw `SELECT ... FOR UPDATE SKIP LOCKED` and `UPDATE ... SET status` against the table, which the publisher role is explicitly not granted.

**What it does not show:** the lease/backoff/dead-letter state machine and the consumer's reorder-and-dedupe obligations. Those are Diagram 8.

```mermaid
%% Diagram: Transactional Outbox — Producer Atomicity
%% Source of truth for C17 §5 — edit this file, then paste the block into C17.
%% Post-R1 shape (C08 §5, C04 §8.2): the producer writes aggregate + dedup +
%% sequence + event in one statement set; the dispatcher reaches the table only
%% through tenant-free SECURITY DEFINER functions (see diagram-08).
%% Render: mmdc -i diagram-04-transactional-outbox.mmd -o diagram-04.svg

sequenceDiagram
    autonumber
    participant App as Application Service (app_runtime)
    participant PG as PostgreSQL 17 (single ACID transaction)
    participant Outbox as outbox.outbox_events + event_dedup + aggregate_sequences
    participant Worker as Outbox Dispatcher (outbox_publisher)
    participant Broker as Message Broker

    rect rgb(240, 248, 255)
    Note over App,Outbox: Atomic transaction boundary
    App->>PG: BEGIN;
    App->>PG: SELECT app.bind_session(:tenant_id, :user_id, :actor_type);
    App->>PG: UPDATE app.deals SET deal_stage = 'VERIFICATION' WHERE deal_id = :id AND deal_stage = 'INITIATION';
    Note over App: 0 rows updated -> ROLLBACK, emit nothing
    App->>Outbox: WITH dedup AS (INSERT ... ON CONFLICT (event_id) DO NOTHING)<br/>seq AS (INSERT ... ON CONFLICT (aggregate_id) DO UPDATE)<br/>INSERT INTO outbox_events ... SELECT FROM seq
    App->>PG: COMMIT;
    end

    Note over PG,Outbox: Duplicate event_id -> dedup returns 0 rows -> no sequence burned, no event written

    Worker->>Outbox: SELECT outbox.claim_batch(100, 300);
    Note over Worker,Outbox: SECURITY DEFINER, owned by NOLOGIN outbox_definer.<br/>Claims PENDING or expired-lease rows across tenants and sets a lease.
    Outbox-->>Worker: Leased batch (event_id, occurred_at, tenant_id, aggregate_seq, payload)
    Worker->>Broker: Publish (at-least-once)
    Broker-->>Worker: ACK
    Worker->>Outbox: SELECT outbox.mark_published(:event_id, :occurred_at, 'PUBLISHED');
    Note over Worker,Outbox: Publisher holds no table privileges and never reads app.* —<br/>the payload must be self-sufficient at produce time.
```

---


## 7. Diagram 5: Extracted Data Hybrid Storage Architecture

**Editable source:** `diagram-05-hybrid-extracted-storage.mmd`

The three storage tiers of aggregate A-10 in one aggregate: canonical relational columns for high-frequency queries, `extracted_fields_payload` JSONB for variable form dictionaries, and `extracted_field_items` rows for per-field provenance (bounding box, confidence). The parser writes all three.

**What it does not show:** the parser's confidence thresholds or the review workflow. Provenance is not optional decoration — it is what makes an extraction reviewable and what `C07` requires.

```mermaid
%% Diagram: Extracted Data Hybrid Storage Architecture
%% Source of truth for C17 §6 — edit this file, then paste the block into C17.
%% Render: mmdc -i diagram-05-hybrid-extracted-storage.mmd -o diagram-05.svg

flowchart LR
    Doc[Document PDF/Image] --> OCR[OCR / Vision Model]
    OCR --> Parser[Hybrid Document Parser]

    subgraph HybridRecord["app.extracted_data_records (Aggregate A-10)"]
        subgraph Tier1["Tier 1: Canonical Relational Columns"]
            C1["cadastral_number (VARCHAR)"]
            C2["transaction_price (NUMERIC)"]
            C3["seller_inn (VARCHAR)"]
            C4["buyer_inn (VARCHAR)"]
            C5["contract_date (DATE)"]
        end

        subgraph Tier2["Tier 2: Semi-Structured JSONB"]
            J1["extracted_fields_payload (JSONB)\n{form_specific_keys, party_addresses,\nmortgagee_details, special_clauses}"]
            J2["ocr_metadata (JSONB)\n{engine_version, page_count, dpi}"]
        end
    end

    subgraph Tier3["Tier 3: Granular Item Table (app.extracted_field_items)"]
        I1["field_key: 'seller_inn'\nvalue: '770123456789'\nbbox: {x1, y1, x2, y2}\nconfidence: 0.9840"]
        I2["field_key: 'transaction_price'\nvalue: '12500000.00'\nbbox: {x1, y1, x2, y2}\nconfidence: 0.9910"]
    end

    Parser -->|Write high-frequency queried columns| Tier1
    Parser -->|Write variable form dictionary| Tier2
    Parser -->|Write bounding box coordinates| Tier3
```

---


## 8. Diagram 6: Double-Entry Ledger Immutability & Balance Verification

**Editable source:** `diagram-06-ledger-immutability.mmd`

The posting path: transaction → session prologue → advisory lock → header row → legs → `COMMIT`, at which point the deferred balance constraint fires and either aborts or accepts the pair. The tamper-prevention branch shows the immutability trigger, and the two trailing nodes show the second layer — `UPDATE`/`DELETE`/`TRUNCATE` revoked from `app_runtime` — and the structural consequence: no `deleted_at`, no `version`, because a soft delete *is* an `UPDATE`.

**What it does not show:** reversal mechanics (a reversal is a new opposite entry, never an edit) or the chart-of-accounts reference data, which is the one mutable table inside A-12.

```mermaid
%% Diagram: Double-Entry Ledger Immutability & Balance Verification
%% Source of truth for C17 §7 — edit this file, then paste the block into C17.
%% Render: mmdc -i diagram-06-ledger-immutability.mmd -o diagram-06.svg

flowchart TD
    Start["Application Financial Posting Call"] --> BeginTx["BEGIN TRANSACTION"]
    BeginTx --> Bind["SELECT app.bind_session(...)"]
    Bind --> Lock["Acquire advisory lock: pg_advisory_xact_lock(tenant_id)"]
    Lock --> InsertEntry["INSERT INTO app.ledger_entries\n(ledger_entry_id, entry_number, description)"]
    InsertEntry --> InsertLegs["INSERT INTO app.posting_legs\nDebit Leg: Account 51 (Bank) = 500,000 RUB\nCredit Leg: Account 62 (Client) = 500,000 RUB"]

    InsertLegs --> CommitAttempt["COMMIT Attempted"]
    CommitAttempt --> BalanceTrigger{"Deferred constraint trigger:\nSum(Debits) == Sum(Credits)?"}

    BalanceTrigger -- "NO (Unbalanced)" --> Abort["RAISE EXCEPTION & ROLLBACK\n(Transaction Aborted)"]
    BalanceTrigger -- "YES (Balanced)" --> CommitSuccess["Commit Succeeded\n(Entries Permanently Recorded)"]

    subgraph TamperPrevention["Trigger Tamper Protection"]
        MutationAttempt["Future UPDATE or DELETE Attempt"] --> TriggerCheck{"trg_ledger_entries_immutable\nFires"}
        TriggerCheck --> RaiseError["RAISE EXCEPTION:\nLedger entries are strictly immutable (INV-038)"]
    end

    CommitSuccess --> PrivilegeLayer["Second layer: UPDATE, DELETE, TRUNCATE\nrevoked from app_runtime (C04 §10.2)"]
    PrivilegeLayer --> NoSoftDelete["No deleted_at, no version column:\nsoft delete is an UPDATE and is impossible here"]
```

---


## 9. Diagram 7: RLS Policy Pair — permissive grant + restrictive hardening

**Editable source:** `diagram-07-rls-policy-pair.mmd`

The correction for PC-TS-01, drawn as evaluation semantics rather than as SQL. PostgreSQL ORs the permissive set (grant) and ANDs the restrictive set (narrowing); **if the permissive set is empty the OR is `false` and every row is denied**. That is exactly what the pre-R1 restrictive-only policy did — the "Empty" subgraph shows it, and it is why scenarios 1, 2 and 5 in the old `C04 §5` could never have passed.

The unbound-session subgraph shows the R1 fail-closed decision: `app.require_tenant_id()` raises `42501` before any row is returned, so a missing context is an error and not a silent empty result. The write path is drawn separately because `INSERT` uses `WITH CHECK` only, and its failure is `42501`, not `23514`. The audit family is included because it uses three policies (append-allow, read-allow, restrictive) rather than two.

**What it does not show:** the generated `DO` loop text (that is `C10` §17.3) or the outbox policy family including the definer's `USING (true)` widening (`C04` §8.1–§8.2).

```mermaid
%% Diagram: RLS Policy Pair — permissive grant + restrictive hardening
%% Source of truth for C17 §8 — edit this file, then paste the block into C17.
%% This is the PC-TS-01 correction: a RESTRICTIVE-only policy set grants nothing,
%% because the OR over an empty permissive set is false.
%% Render: mmdc -i diagram-07-rls-policy-pair.mmd -o diagram-07.svg

flowchart TD
    Q["Query issued as app_runtime on a tenant-scoped table"] --> Eval{"PostgreSQL policy evaluation"]

    Eval --> Perm{"PERMISSIVE policies with USING<br/>tenant_isolation_allow"}
    Eval --> Restr{"RESTRICTIVE policies with USING<br/>tenant_isolation_hard"}

    Perm -->|"OR over the permissive set"| PermRes["grant = true or false"]
    Restr -->|"AND over the restrictive set"| RestrRes["harden = true or false"]

    PermRes --> Combine{"row_is_visible =<br/>grant AND harden"}
    RestrRes --> Combine

    Combine -->|"both true"| Visible["Row returned: this tenant only"]
    Combine -->|"either false"| Hidden["Row not visible: no error"]

    subgraph Unbound["Missing context — fail closed, loudly"]
        NoBind["bind_session never called"] --> Require["app.require_tenant_id() raises<br/>42501 insufficient_privilege"]
        Require --> Err["Statement fails. NOT an empty result set."]
    end

    subgraph Empty["Pre-R1 defect, shown for contrast"]
        RestrictiveOnly["AS RESTRICTIVE only, zero PERMISSIVE"] --> DenyAll["OR over empty set = false<br/>every row denied"]
        DenyAll --> Silent["SELECT returned 0 rows with no error:<br/>scenarios 1, 2 and 5 could not pass"]
    end

    subgraph Writes["Write path uses WITH CHECK, not USING"]
        Ins["INSERT with tenant_id = other tenant"] --> Check["new_row_allowed = permissive OR-set AND restrictive AND-set"]
        Check --> Bad["42501 new row violates row-level security policy"]
    end

    subgraph Audit["audit.audit_records — different family (C04 §7)"]
        AIns["audit_append_allow: PERMISSIVE FOR INSERT<br/>TO app_runtime, audit_logger"]
        ASel["audit_read_allow: PERMISSIVE FOR SELECT<br/>TO app_runtime, app_readonly_rep"]
        AHard["tenant_isolation_hard: RESTRICTIVE FOR ALL<br/>TO PUBLIC"]
    end

    Visible --> PolicyCount["Conformance gate: exactly 2 policies per app table,<br/>3 on audit. 1 permissive + 1 restrictive is the floor."]
```

---


## 10. Diagram 8: Outbox Lease, Dedup and Per-Aggregate Sequence Flow

**Editable source:** `diagram-08-outbox-lease-dedup-sequence.mmd`

The three mechanisms the consumer contract rests on, in one picture:

- **Event identity** (`event_dedup`, PK on `event_id`): the producer's `ON CONFLICT DO NOTHING` returns zero rows on a duplicate, which propagates so that no sequence is burned and no event is written. Global uniqueness of `event_id` inside `outbox_events` is impossible under partitioning (`PRIMARY KEY (occurred_at, event_id)`), which is why identity lives in the dedup table.
- **Ordering** (`aggregate_sequences`): `last_seq + 1` under a row lock gives a monotonic, gapless, duplicate-free `aggregate_seq` equal to commit order. Publication order is not guaranteed.
- **Crash recovery** (the lease): `claim_batch` sets `locked_until` and leaves `attempts` unchanged; a lapsed lease is swept back to `PENDING` with `attempts + 1`; five attempts quarantines the row to `DEAD_LETTER` with an archive row in the same transaction; replay resets to `PENDING` without writing a second archive row.

The consumer subgraph is the obligation, not an implementation: dedupe on `event_id` in your own table, order on `aggregate_seq`, and treat a gap as a waiting condition.

**What it does not show:** backoff timing arithmetic in SQL (`C08 §6.5`), the advisory-lock single-instance sweep (`C08 §6.3`), or retention/partition drop, which is the durability boundary (`C08 §9`).

```mermaid
%% Diagram: Outbox Lease, Dedup and Per-Aggregate Sequence Flow
%% Source of truth for C17 §9 — edit this file, then paste the block into C17.
%% Covers the three mechanisms the consumer contract depends on: event identity
%% (event_dedup), ordering (aggregate_sequences), and crash recovery (lease).
%% Render: mmdc -i diagram-08-outbox-lease-dedup-sequence.mmd -o diagram-08.svg

flowchart TD

    subgraph Producer["Producer — one statement, one transaction (C08 §5)"]
        P0["Aggregate UPDATE<br/>0 rows updated -> ROLLBACK, emit nothing"]
        P1{"INSERT outbox.event_dedup (event_id)<br/>ON CONFLICT (event_id) DO NOTHING"}
        P2["INSERT outbox.aggregate_sequences<br/>ON CONFLICT (aggregate_id) DO UPDATE<br/>last_seq = last_seq + 1"]
        P3["INSERT outbox.outbox_events<br/>PK (occurred_at, event_id)<br/>aggregate_seq from P2"]
        PDup["0 rows: duplicate submission suppressed.<br/>No sequence burned, no gap created."]
        P0 --> P1
        P1 -->|"new event_id"| P2
        P1 -->|"already seen"| PDup
        P2 --> P3
    end

    subgraph Lease["Dispatcher lease lifecycle (C08 §6)"]
        L0["PENDING, attempts = 0, next_attempt_at <= now()"]
        L1["claim_batch: status = PROCESSING,<br/>claimed_by, locked_until = now() + lease<br/>attempts UNCHANGED"]
        L2["PUBLISHED: published_at set, lease cleared<br/>terminal"]
        L3["Publish failed: attempts + 1,<br/>next_attempt_at = now() + 5s * 2^attempts (cap 1h)<br/>back to PENDING"]
        L4["attempts reaches 5:<br/>status = DEAD_LETTER + archive row<br/>in the same transaction"]
        L5["Lease expired sweep (advisory-lock single instance):<br/>attempts + 1, lease cleared, LAST_ERROR = LEASE_EXPIRED"]
        L6["Replay (operator action):<br/>status = PENDING, attempts = 0, lease cleared,<br/>NO archive write"]
        L0 --> L1
        L1 -->|"broker ACK"| L2
        L1 -->|"broker NACK"| L3
        L1 -->|"worker dies, lease lapses"| L5
        L3 --> L0
        L5 -->|"attempts < 5"| L0
        L5 -->|"attempts >= 5"| L4
        L3 --> L4
        L4 --> L6
        L6 --> L0
    end

    subgraph Archive["Quarantine archive — one-way (C08 §2.4)"]
        A1["outbox.outbox_dead_letter<br/>no unique constraint on event_id"]
        A2["A replayed event that fails again<br/>creates a SECOND archive row (MAX_ATTEMPTS)"]
        A1 --- A2
    end

    subgraph Consumer["Consumer obligations (C08 §11)"]
        C1["Dedupe on event_id in the consumer's own table,<br/>same transaction as its state change"]
        C2["Order on aggregate_seq, never occurred_at:<br/>track last_applied_seq per aggregate_id"]
        C3{"Gap detected?"}
        C4["Park out of order with a bounded wait and alert<br/>— a gap is a waiting condition, not an error"]
        C5["Apply in order, advance last_applied_seq"]
        C1 --> C2
        C2 --> C3
        C3 -->|"yes"| C4
        C3 -->|"no"| C5
    end

    P3 -->|"at-least-once delivery"| C1
    L2 -->|"broker"| C1
    L4 --> A1
    L5 -.->|"exhausted lease"| A1
```

---


---

## 11. Diagram integrity

| Check | Expected |
|---|---|
| `.mmd` files in this directory | 8, named `diagram-01…08-*.mmd` |
| Embedded Mermaid blocks in this document | 8, one per section §3–§10 |
| Block ↔ file equality | byte-identical, including `%%` header comment lines |
| Mermaid directives | 8 valid opening directives: `flowchart TD`, `sequenceDiagram`, `erDiagram`, `sequenceDiagram`, `flowchart LR`, `flowchart TD`, `flowchart TD`, `flowchart TD` |
| Rendered images committed | none — build artefacts |

A block that no longer matches its file is stale and must be re-pasted from the file. This document makes no claim that any diagram was rendered by a tool during R1; the directive check above is a text check.

---

## R1 Changes

- **PC-TH-10 (Low):** extracted every Mermaid block into a standalone source file — `diagram-01-cluster-namespace-topology.mmd`, `diagram-02-rls-isolation-flow.mmd`, `diagram-03-core-entity-relationship.mmd`, `diagram-04-transactional-outbox.mmd`, `diagram-05-hybrid-extracted-storage.mmd`, `diagram-06-ledger-immutability.mmd` — restoring the convention Packages A and B already follow, so the diagrams are genuinely editable outside a 10 KB markdown file.
- **PC-TH-10:** added §2, the editorial contract: the `.mmd` is the source of truth, the embedded block is a byte-identical copy, and a disagreement is a defect in this document. Added §1's catalog with file names and §11's integrity checks.
- **PC-TS-01 / PC-TH-06:** added Diagram 7 (RLS permissive+restrictive policy pair, with the pre-R1 deny-all shown for contrast and the fail-closed `42501` unbound-session path) and Diagram 8 (outbox dedup / `aggregate_seq` / lease / reclaim / dead-letter / replay, plus the consumer's dedupe-and-reorder obligations). Neither behaviour was covered by the existing six.
- **PC-TS-01, PC-TS-04:** corrected Diagram 2, which evaluated a "Restrictive RLS Policy" alone and showed a bare `set_config`; it now shows the `bind_session` prologue and the permissive+restrictive pair. Corrected Diagram 4, which had the worker issuing raw `SELECT ... FOR UPDATE SKIP LOCKED` and `UPDATE ... SET status` that `outbox_publisher` is not granted; it now shows `outbox.claim_batch()` / `outbox.mark_published()`.
- **PC-TH-03:** status changed from "PROPOSED — READY FOR INDEPENDENT REVIEW" to `DOCUMENTED (diagrams), NOT EXECUTION-VERIFIED`, matching `C12 §2.1`. Added §2.4: a diagram is an illustration, never evidence, and every expected outcome drawn in this set is `SPECIFIED` until the corresponding `C12` test runs.
- Diagram 1, 3, 5 and 6 content is unchanged from the R1 baseline apart from the addition of the `%%` header comment in their source files.
