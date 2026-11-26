# C14 — Open Questions and Technical Risks

**Package:** P0.6-C — Database Architecture  
**Artifact:** C14  
**Package ID:** `pkg-database-002`  
**Phase:** P0.6-C  
**Status:** PROPOSED — READY FOR INDEPENDENT REVIEW  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Engine:** PostgreSQL 17.x

---

## 1. Executive Summary & Purpose

This document records unresolved questions, legal validation gates, and technical risks identified during the P0.6-C Database Architecture design phase, along with their concrete architectural mitigations.

In accordance with owner instructions and project governance:
- Unresolved issues are recorded transparently and never silently bypassed.
- Russian legal gates (L-001 through L-007) are tracked in Project Memory as blocker `block-007`.

---

## 2. Legal Validation Gates (L-001 through L-007)

Owner Decision P0.6-B established that specialist legal validation for L-001 through L-007 is required before **implementation** of regulatory domains **D10 (Russian Tax & Regulatory Support)** and **D16 (Risk Detection & Compliance)** only. It does not block unrelated architecture work or database design.

Package C addresses these gates by designing schema placeholders without hard-coding unvalidated legal rules:

| Legal Gate | Statutory Reference | Core Legal Uncertainty | Package C Database Mitigation |
|------------|---------------------|------------------------|-------------------------------|
| **L-001** | 152-FZ (Personal Data) | Scope and expiration of client consent for OCR extraction and multi-agent sharing. | Neutral audit schema (`audit.audit_records`) and client consent flags. No automated data destruction triggers until legal sign-off. |
| **L-002** | 115-FZ (Anti-Money Laundering) | Mandatory reporting thresholds and threshold transaction criteria for realtors. | Table `app.compliance_check_results` marked strictly advisory (`is_advisory = true`). No autonomous reporting triggers. |
| **L-003** | 218-FZ (Rosreestr) | Evidentiary status of non-certified API cadastral extracts vs official certified EGRN. | Table `app.cadastral_references` stores raw JSONB and verification timestamp; does not assert definitive title guarantee. |
| **L-004** | Civil Code RF (ГК РФ) | Standard required clauses for valid DKP / DDU contracts and electronic execution. | Extraction schema captures extracted fields as data, leaving legal validity determination to human agents / notaries. |
| **L-005** | 63-FZ (Electronic Signatures) | Admissibility of Simple Electronic Signatures (ПЭП) vs Qualified Electronic Signatures (КЭП). | Table `app.document_versions` records signature hashes and certificates neutrally without asserting legal equivalence. |
| **L-006** | Archival & Tax Code | Statutory retention period (3 vs 5 vs 75 years) for transaction records. | `audit.audit_records` and `app.deals` partitioned quarterly/monthly; retention is a **configurable deployment parameter** with no statutory figure asserted until L-006 returns (PC-TS-10). |
| **L-007** | 152-FZ (Data Localization) | Permissibility of external cloud AI inference models on personal data. | Database cluster configured strictly for on-premise / domestic Russian cloud hosting. AI prompts store tokenized IDs. |

---

## 3. Technical Risks & Architectural Mitigations

```
+----------------------------------------------------------------------------------------------------+
|                                    Technical Risk Matrix                                           |
+---------------------+-------------------+---------------------+------------------------------------+
| Risk Description    | Severity          | Impact              | Architectural Mitigation           |
+---------------------+-------------------+---------------------+------------------------------------+
| 1. PgBouncer Tx     | High              | Prepared statement  | Configure asyncpg with             |
|    Pooling Conflict |                   | protocol errors     | statement_cache_size = 0 or use    |
|                     |                   |                     | PgBouncer 1.21+ protocol pooling   |
| 2. JSONB Storage    | Medium            | High TOAST table    | Granular child table               |
|    Bloat in OCR     |                   | bloat, memory       | extracted_field_items separates    |
|                     |                   | pressure            | bounding boxes from root payload   |
| 3. High-Volume      | Medium            | Table bloat, vacuum | Monthly declarative range          |
|    Outbox Churn     |                   | worker starvation   | partitioning with fast partition   |
|                     |                   |                     | truncation (DROP TABLE)            |
| 4. RLS Query Plan   | Medium            | Suboptimal plans    | Mandatory composite B-trees        |
|    Overhead         |                   | across complex joins| leading with tenant_id; no         |
|                     |                   |                     | cross-domain joins in OLTP path    |
+---------------------+-------------------+---------------------+------------------------------------+
```

### Detailed Mitigation Analysis

#### Risk 1: PgBouncer Transaction Pooling vs Prepared Statements
- *The Hazard:* In transaction pooling mode, PgBouncer assigns a physical connection to a client only for the duration of a single transaction. Traditional client-side prepared statements (named statements) fail because subsequent transactions may hit different physical connections where the statement is not prepared.
- *Mitigation:* The backend database driver (`asyncpg` via SQLAlchemy) is explicitly configured with `statement_cache_size = 0` (or uses unnamed prepared statements). Alternatively, deployment on PgBouncer 1.21+ with `max_prepared_statements` enabled handles protocol-level prepared statement tracking transparently.

#### Risk 2: JSONB Storage Bloat and TOAST Overhead
- *The Hazard:* OCR results from a 50-page mortgage agreement can produce multiple megabytes of word coordinates and bounding box data. Storing this in a single `JSONB` column pushes records into PostgreSQL TOAST (The Oversized-Attribute Storage Technique) tables, slowing down standard index scans on `app.extracted_data_records`.
- *Mitigation:* The three-tier hybrid storage model (C07) isolates coordinate-level bounding boxes into the separate child table `app.extracted_field_items`. The root table contains only canonical relational columns and a compact dictionary of extracted field strings, keeping row sizes under 2KB and avoiding TOAST lookups during routine list queries.

#### Risk 3: High-Volume Outbox Churn
- *The Hazard:* High event volume (thousands of events per day) followed by rapid updates to `status = 'PUBLISHED'` generates massive MVCC dead tuple churn in PostgreSQL.
- *Mitigation:* Centralized range partitioning by month (C08). Routine maintenance drops expired partitions cleanly without table-level locking or vacuum contention. Unprocessed events are polled via a partial index `WHERE status IN ('PENDING', 'PROCESSING')`, completely ignoring millions of historical published records.

#### Risk 4: RLS Planning Overhead
- *The Hazard:* Adding `tenant_id = current_setting(...)` to every table expression can complicate PostgreSQL query optimizer cost calculations, leading to accidental sequential scans if indexes are poorly aligned.
- *Mitigation:* Every single table in schema `app` includes composite B-tree indexes where `tenant_id` is the leading column (C06). The planner reliably uses index range scans with constant cost factors.

---

## 5. R1 Residual Risks (declared, not resolved)

| ID | Residual risk | Why it remains |
|---|---|---|
| R1-R-01 | **Nothing in Package C has been executed.** No database was created; no constraint, policy or trigger has ever run. | R1 is documentation-only by owner authorisation. |
| R1-R-02 | `app.workspaces` and `app.business_ownership` are newly specified in R1 to satisfy ADR-P0.6-B-001; they have no implementation precedent and their FK graph has not been exercised. | New design in R1 (PC-PI-09). |
| R1-R-03 | The outbox dedup/sequence design relies on producer discipline: the three-statement producer transaction must not be decomposed by the ORM's transaction manager. | Package D implementation risk (PC-OS-05/06). |
| R1-R-04 | RLS correctness depends on *every* connection path calling `app.bind_session`; a single raw connection bypasses the fail-closed guard and errors loudly rather than silently, but still breaks that request. | Package D middleware obligation. |
| R1-R-05 | Retention windows, statutory periods and D10/D16 rule parameters remain unresolved pending L-001…L-007. | Legal validation gate (block-007). |
| R1-R-06 | Event payload contract schemas for the ~20 B08 inter-domain contracts are still not published per event type; only the envelope is specified. | Out of R1 scope; required before Package D event handlers. |

All six are carried into the second-review scope; none is a silent assumption.

## R1 Changes

- **PC-TS-10**: L-006 mitigation rewritten — configurable retention parameter, no statutory figure asserted.
- **PC-OS-01/PC-OS-08** (pointer): the JSONB-validation and outbox-retention corrections live in C07/C08; this artifact records the residual risk rather than restating the design.
- Added §5 residual-risk register (R1-R-01…R1-R-06) so unresolved items are visible instead of being closed by declaration.
