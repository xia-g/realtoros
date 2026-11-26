# REALTOROS — P0.6-E: Risk & Decision Register

**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Git Baseline HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Status:** DRAFT / PREPARATION (Phase P0.6-E-PREP)  
**Author:** Hermes — Chief Architect & Database Implementation Architect  
**Upstream Architecture:** Package C, Package D, ADR-P0.6-C-001..008

---

## 1. Executive Summary

This register tracks architectural, technical, operational, and governance risks associated with Phase P0.6-E (Database Bootstrap & PostgreSQL Implementation), identifies required Owner decisions, and explicitly enumerates all operations that remain strictly prohibited until explicit authorization.

---

## 2. Risk Register

| Risk ID | Category | Description | Likelihood | Impact | Severity | Mitigation Strategy |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **RSK-DB-01** | Security | Session context leakage across pooled async connections (`F01`). | Medium | Critical | High | Implement connection pool `checkin` listener executing `RESET ALL` to guarantee no tenant context survives pool return. |
| **RSK-DB-02** | Security | RLS bypass if application connects with table owner or superuser role. | Low | Critical | High | Enforce strict role separation: `app_runtime` has no ownership or BYPASSRLS; enforce `FORCE ROW LEVEL SECURITY`. |
| **RSK-DB-03** | Reliability | Partition table explosion or missing quarterly audit / monthly outbox partitions. | Medium | High | Medium | Implement automated idempotent pre-provisioning procedures (`provision_quarterly_partitions`, `provision_monthly_partitions`) 90 days in advance. |
| **RSK-DB-04** | Performance | Outbox publisher worker lock contention or deadlocks under high concurrency. | Medium | High | Medium | Use `FOR UPDATE SKIP LOCKED` with small batch sizes (e.g., 50–100 events) and short lock leases (60s) with automated dead letter routing. |
| **RSK-DB-05** | Consistency | In-memory consumer deduplication failing on container restart (`F04`). | High | High | High | Implement persistent PostgreSQL table `app.consumer_dedup_log` with composite primary key `(tenant_id, consumer_name, event_id)`. |
| **RSK-DB-06** | Operational | Accidental destructive operation against existing database cluster. | Low | Critical | High | Maintain Target Safety Guard in `backend/migrations/env.py`; require explicit Owner authorization for all destructive operations. |

---

## 3. Required Owner Decisions for Phase P0.6-E

The following formal decisions are required from the Project Owner prior to initiating PostgreSQL implementation:

1. **Decision D-E-01: Authorization to Initiate Phase P0.6-E Execution**
   - *Question:* Does the Owner authorize commencement of Phase P0.6-E implementation (DDL execution, role provisioning, and integration testing against local/test PostgreSQL)?
   - *Status:* **PENDING OWNER DECISION** (Implementation remains NOT STARTED).

2. **Decision D-E-02: Approval of Clean Target-State Reset of Test/Dev Database**
   - *Question:* Does the Owner confirm discarding the 70 legacy migration scripts (`backend/migrations/versions/001` through `070`) and archiving them to `backend/migrations/legacy_archive/` in favor of a greenfield baseline derived from C10?
   - *Recommendation:* Approve per ADR-P0.6-A-004 and ADR-P0.6-C-001.
   - *Status:* **RECOMMENDED FOR APPROVAL**

3. **Decision D-E-03: Approval of Persistent Consumer Deduplication Store (`app.consumer_dedup_log`)**
   - *Question:* Does the Owner approve introducing the `app.consumer_dedup_log` table with 90-day retention pruning to resolve finding F04?
   - *Recommendation:* Approve to satisfy RP-006, RP-014, and prevent duplicate event processing across worker instances.
   - *Status:* **RECOMMENDED FOR APPROVAL**

4. **Decision D-E-04: Target Database DSN Registration in Target Safety Guard**
   - *Question:* Does the Owner approve adding the target staging/test database URL pattern to the `backend/migrations/env.py` allowlist?
   - *Recommendation:* Approve for designated test environments.
   - *Status:* **RECOMMENDED FOR APPROVAL**

---

## 4. Strictly Unauthorized Operations

Until explicit Owner authorization is granted for Phase P0.6-E execution, the following operations remain **STRICTLY PROHIBITED**:
- Executing SQL or DDL against any PostgreSQL cluster.
- Running `alembic upgrade`, `alembic downgrade`, or `alembic stamp`.
- Connecting to live databases via application runtime or migration tools.
- Modifying backend application code (`backend/app/`, `backend/domains/`, `backend/platform/`).
- Performing Git commits, checkouts, branches, resets, or pushes.
