# REALTOROS — P0.6-C-R2 INDEPENDENT ARCHITECTURE REVIEW
## Slice R2-B: Outbox, Reliability & Storage Operations Architecture Review

**Role:** Antigravity — Independent Principal Architect / Database Architect / Security Architect  
**Package:** `pkg-database-002` (P0.6-C Database Architecture)  
**Task ID:** `p0-6-c-r2`  
**Review Target:** Documents C06, C07, C08, C10, C13 (ADR-004, ADR-006, ADR-007)  
**Baseline Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Review Date:** 2026-11-22  
**Review Verdict:** **CONDITIONAL PASS**

---

### 1. Executive Summary & Review Scope

Slice R2-B evaluates the transactional outbox subsystem, reliability patterns, partitioned table operations, and document intelligence persistence, focusing on:
1. Transactional Outbox pattern design (`outbox.outbox_events` schema, event envelope, monthly partitioning).
2. Reliability primitives: Lease management (`locked_until`, `claimed_by`), stale lease reclamation, Dead-Letter Queue (`outbox.outbox_dead_letter`), and exponential backoff retry policies.
3. Concurrency control: Aggregate event sequencing (`outbox.aggregate_sequences`), producer idempotency (`outbox.event_dedup`), and consumer deduplication responsibilities.
4. Partition lifecycle operations: Automated monthly partition creation, retention windows, and maintenance logging (`outbox.partition_maintenance_log`).
5. Hybrid Tier-1 / Tier-2 / Tier-3 persistence for Document Intelligence (C07) and payload validation.

---

### 2. Detailed Technical Evaluation

#### 2.1 Transactional Outbox & Event Envelope Design
- **Table Topology:** `outbox.outbox_events` is partitioned by month (`PARTITION BY RANGE (created_at)`), resolving the table bloat problem identified in earlier designs.
- **Event Envelope Schema:** Envelope adheres to standard CloudEvents / DDD event structure:
  - `event_id` (UUID PK)
  - `tenant_id` (UUID, tenant-scoped with dual-policy RLS)
  - `aggregate_type`, `aggregate_id` (Domain source attribution)
  - `event_type` (Dot-separated domain event name)
  - `payload` (JSONB business state delta)
  - `metadata` (JSONB trace context, correlation ID, causation ID)
  - `aggregate_seq` (BIGINT strictly monotonic sequence per aggregate)
  - `status` (`PENDING`, `PROCESSING`, `PUBLISHED`, `FAILED`, `DEAD_LETTER`)
- **Evaluation:** The envelope design cleanly decouples domain transactions from external message brokers (Kafka/RabbitMQ) while guaranteeing atomic state-and-event emission.

#### 2.2 Reliability, Lease Locks & Dead-Letter Handling
- **Remediation of `PC-OS-04` & `PC-OS-07`:**
  - R1 added `locked_until TIMESTAMPTZ` and `claimed_by TEXT` to prevent concurrent publisher workers from duplicating work.
  - A lease expiry sweep handles crashed workers by resetting `PROCESSING` rows where `locked_until < now()` back to `PENDING`.
  - Exponential backoff is calculated as `base_delay * 2^(attempts-1)` capped at a maximum interval. Attempts are incremented only upon processing failure.
  - Rows exceeding max retries (`attempts >= 5`) are atomically moved to `outbox.outbox_dead_letter` within a single transaction, preventing toxic messages from permanently stalling partition queues.
- **Evaluation:** **PASS**. Reliability architecture is production-grade.

#### 2.3 Aggregate Sequencing & Idempotency
- **Ordering Guarantee (Remediation of `PC-OS-06`):**
  - C08 §2.3 and C10 §9.5 define `outbox.aggregate_sequences(tenant_id, aggregate_type, aggregate_id, current_seq)`.
  - During domain event generation, the sequence row is locked via `SELECT current_seq FOR UPDATE`, incremented, and assigned to `outbox_events.aggregate_seq`.
  - Package C explicitly clarifies that global event ordering across different aggregates is neither promised nor needed; per-aggregate monotonic ordering is strictly guaranteed.
- **Producer Idempotency (Remediation of `PC-OS-05`):**
  - C08 §2.2 and C10 §9.4 define `outbox.event_dedup(tenant_id, deduplication_key, event_id, created_at)`.
  - Retried commands or duplicate webhooks writing the same `deduplication_key` fail on unique constraint violation, guaranteeing exactly-once transactional emission.
- **Evaluation:** **PASS**. Resolves `PC-OS-05` and `PC-OS-06`.

#### 2.4 Document Intelligence Hybrid Persistence (C07)
- **3-Tier Storage Model:**
  - *Tier-1 (Relational Core):* `app.documents` and `app.document_versions` track metadata, storage URIs, checksums, and workflow states.
  - *Tier-2 (Structured Extraction):* `app.extracted_data_records` stores canonical validated JSONB payloads along with extraction status, validation scores, and OCR confidence.
  - *Tier-3 (Granular Field Audit):* `app.extracted_field_items` normalizes critical extracted fields (e.g., cadastral number, contract date, monetary amount) with bounding boxes, confidence ratings, and review status.
- **Schema Validation & Confidence Constraints (Remediation of `PC-OS-01`, `PC-OS-02`, `PC-OS-03`):**
  - `app.document_class_schemas` establishes JSON schema registries per document type.
  - C07 §3.2 guards numeric typecasting with exception trapping to prevent invalid OCR text (e.g. `'10O,000'`) from aborting transactions.
  - C10 §7.0c adds composite unique constraints and check constraints on confidence ranges (`0.0 <= confidence <= 1.0`).
- **Evaluation:** **PASS**. Resolves `PC-OS-01`, `PC-OS-02`, and `PC-OS-03`.

#### 2.5 Operational Divergence and Missing Code in C10 Bootstrap
While the design documents C07 and C08 are thorough, independent review revealed that the canonical bootstrap script C10 omitted critical operational functions:
1. **Missing Outbox Publisher Procedures:**
   - C04 §8 and C08 specify `outbox.claim_batch()`, `outbox.mark_published()`, and `outbox.fn_enforce_new_event_shape()`. None of these exist in C10 (0 occurrences).
   - As noted in Slice R2-A, C10 fell back to granting `BYPASSRLS` directly to `outbox_publisher`.
2. **Missing Partition Maintenance Functions:**
   - C08 §9 defines automated partition maintenance procedures (`outbox.fn_ensure_partitions()`, `outbox.fn_retire_partition()`). Neither is created in C10.
3. **Missing Document Validation Triggers:**
   - C07 §3 defines `app.fn_validate_extraction_payload()` and `app.fn_sync_extracted_canonical_columns()`. These triggers are omitted from C10.

---

### 3. Summary of Findings in Slice R2-B

| Finding ID | Severity | Description | Status |
|---|---|---|---|
| **R2-NEW-01** | High | C10 omits `outbox.claim_batch()` and grants `BYPASSRLS` to `outbox_publisher`. | OPEN (Cross-referenced with R2-A) |
| **R2-NEW-03b**| Medium | `outbox.fn_ensure_partitions()`, `outbox.mark_published()`, and C07 extraction validation triggers are missing from C10. | OPEN |

---

### 4. Slice Verdict & Recommendations

**Verdict: CONDITIONAL PASS**

The architectural patterns, partition strategy, event envelope schemas, lease lock recovery, dead-letter routing, and aggregate sequencing are outstanding and fully address all 10 original Outbox findings (PC-OS-01 through PC-OS-10). The condition for acceptance is reconciling the C10 bootstrap script to include the specified stored procedures (`claim_batch`, partition maintenance, extraction triggers) prior to Package D migration execution.
