# REALTOROS — P0.6-E FINDINGS & REMEDIATION PLAN
## Register of Independent Acceptance Findings & Prescribed Remediation

**Authority:** Antigravity — Independent Principal Architect / Database Architecture Auditor  
**Repository:** `/home/xiag/real-estate-os`  
**Git HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Task ID:** `p0-6-e-independent-acceptance-review`  
**Audit Date:** 2026-11-23  

---

## 1. Register of Findings

| ID | Title | Severity | Impacted Component | Root Cause | Remediation Action | Status |
|:---:|:---|:---:|:---|:---|:---|:---:|
| **F-01** | Aggregate Table Registry Misalignment | **High** | `backend/platform/database/postgres_repository.py` | Copy-paste misalignment during initial registry mapping setup; 6 aggregates mapped to foreign tables. | Update mapping tuples to point to dedicated PostgreSQL tables. Expand test suite. | **OPEN (Requires Remediation)** |
| **F-02** | Physical Relation Count & Analytics Discrepancy | **Medium** | Hermes P0.6-E Report / Documentation | Hermes report claimed 84 physical relations and 4 analytics tables. Actual catalog has 76 relations and 0 analytics tables. | Reconcile documentation to reflect exact 76 relations and document deferral of analytics read models. | **OPEN (Documentation)** |
| **F-03** | Audit Partition Count Discrepancy | **Medium** | Hermes P0.6-E Report / Documentation | Hermes report claimed 4 quarterly partitions. Actual catalog has 3 partitions (default + 2026-Q4 + 2027-Q1). | Document intentional omission of historical 2026-Q1..Q3 partitions under Clean Target-State strategy. | **OPEN (Documentation)** |
| **F-04** | Project Memory `rls_forced_tables` Discrepancy | **Low** | Project Memory (`ev-031`) | `ev-031` logged 49 RLS forced tables; actual catalog has 52 in `app` (and 63 total across all schemas). | Reconcile Project Memory metrics via `pm_register_verification_evidence`. | **OPEN (Governance)** |

---

## 2. Detailed Findings Description & Prescribed Actions

### Finding F-01 (High): Aggregate Table Registry Misalignment in `postgres_repository.py`
- **Location:** [backend/platform/database/postgres_repository.py](file:///home/xiag/real-estate-os/backend/platform/database/postgres_repository.py#L31-L48)
- **Defect Description:** The `AGGREGATE_TABLE_REGISTRY` contains 6 incorrect tuples:
  - `LedgerEntry` maps to `("app", "chart_of_accounts", "account_id")` instead of `("app", "ledger_entries", "ledger_entry_id")`
  - `FinancialIntent` maps to `("app", "chart_of_accounts", "account_id")` instead of `("app", "financial_intents", "financial_intent_id")`
  - `ComplianceCheck` maps to `("app", "extracted_data_records", "extracted_data_id")` instead of `("app", "compliance_check_results", "compliance_check_id")`
  - `RiskScore` maps to `("app", "deals", "deal_id")` instead of `("app", "risk_scores", "risk_score_id")`
  - `IntegrationAdapter` maps to `("app", "feature_flags", "feature_flag_id")` instead of `("app", "integration_adapters", "integration_id")`
  - `Metric` maps to `("app", "feature_flags", "feature_flag_id")` instead of `("app", "metrics", "metric_id")`
- **Impact:** Any code instantiating a repository for these 6 aggregates (e.g., `PostgresRepository[LedgerEntry]`) will issue queries against the wrong database tables, resulting in runtime SQL column errors or silent data corruption.
- **Prescribed Remediation for Hermes (`p0-6-e-r1`):**
  1. Edit `backend/platform/database/postgres_repository.py` lines 32–33, 35–36, 46–47 to reference the correct tables and primary key columns.
  2. Add unit tests in `tests/integration/database/test_repository.py` ensuring that every aggregate registered in `AGGREGATE_TABLE_REGISTRY` correctly resolves to its corresponding physical table in PostgreSQL.

---

### Finding F-02 (Medium): Physical Relation Count & Analytics Schema Discrepancy
- **Location:** Hermes P0.6-E Execution Report
- **Defect Description:** Hermes reported 84 physical relations and 4 analytics tables. Actual catalog inspection shows:
  - `app`: 53 base tables
  - `audit`: 4 relations (1 partitioned root + 3 partitions)
  - `outbox`: 10 relations (1 partitioned root + 5 partitions + 4 standalone)
  - `public`: 9 base tables
  - `analytics`: 0 tables (schema exists, 0 relations)
  - Total: **76 relations**.
- **Prescribed Remediation for Hermes (`p0-6-e-r1`):**
  Reconcile the object count documentation. Clarify that schema `analytics` exists as an architectural placeholder, but analytical tables are deferred to Phase P0.8.

---

### Finding F-03 (Medium): Audit Partition Count Discrepancy
- **Location:** Hermes P0.6-E Execution Report
- **Defect Description:** Hermes reported 4 quarterly audit partitions. The database actually contains:
  - `audit_records_default`
  - `audit_records_y2026q4`
  - `audit_records_y2027q1`
  Total: 3 partitions. Historical quarters (2026-Q1 to 2026-Q3) were not generated.
- **Prescribed Remediation for Hermes (`p0-6-e-r1`):**
  Update documentation to state that under the Clean Target-State model, historical quarterly partitions are unnecessary because historical data was purged, and the default partition catches any records outside the active quarterly ranges.

---

### Finding F-04 (Low): Project Memory `rls_forced_tables` Discrepancy
- **Location:** `docs/project_memory/VERIFICATION_EVIDENCE.json` (`ev-031`)
- **Defect Description:** `ev-031` recorded `rls_forced_tables: 49`. The actual live catalog has 52 forced RLS tables in schema `app`, plus 4 in `audit` and 7 in `outbox` (total 63 forced RLS relations).
- **Prescribed Remediation:** Antigravity will register `ev-032` recording the verified catalog metrics.

---

## 3. Workflow & Next Authorized Action

1. **Hermes Remediation Task:** The Owner will authorize Hermes to execute task `p0-6-e-r1` (Bounded Repository & Documentation Remediation).
2. **Re-Review:** Antigravity will perform a rapid re-review of `p0-6-e-r1`.
3. **Unconditional PASS:** Upon successful re-review, P0.6-E will transition from `CONDITIONAL PASS` to `PASS`, enabling progression to Phase P0.7.
