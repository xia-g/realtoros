# D09 — Audit Logging & Compliance Integration

**Package:** P0.6-D — Backend Architecture  
**Artifact:** D09  
**Package ID:** `pkg-backend-002`  
**Phase:** P0.6-D  
**Status:** PROPOSED — ARCHITECTURE DESIGN COMPLETE (R1 RECONCILED)  
**Baseline:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Decision Alignment:** `ADR-P0.6-D-002`, `ADR-P0.6-C-007`  
**Reconciliation Target:** `C09_AUDIT_AND_COMPLIANCE_PERSISTENCE.md` §1–4 (Table `audit.audit_records`, composite PK, quarterly partitions, four-layer immutability, exact vocabulary)

---

## 1. Canonical Audit Architecture: `audit.audit_records` (D1-CRIT-02)

In strict adherence to Package C (`C09_AUDIT_AND_COMPLIANCE_PERSISTENCE.md` and `C10_BOOTSTRAP_AND_INITIALIZATION_ARCHITECTURE.md`), REALTOROS records all state changes in `audit.audit_records`. The conflicting `audit.audit_logs` model is completely removed.

### 1.1 Canonical DDL & Column Contract (C09 §2)

```sql
CREATE TABLE audit.audit_records (
    recorded_at        timestamptz NOT NULL DEFAULT clock_timestamp(),
    audit_record_id    uuid        NOT NULL DEFAULT gen_random_uuid(),
    tenant_id          uuid        NOT NULL,
    table_schema       text        NOT NULL,
    table_name         text        NOT NULL,
    record_id          uuid        NOT NULL,
    action             text        NOT NULL,
    actor_type         text        NOT NULL,
    actor_user_id      uuid,
    actor_service_id   text,
    client_ip          inet,
    client_user_agent  text,
    statement_metadata jsonb,
    before_state       jsonb,
    after_state        jsonb,
    changed_fields     jsonb,
    transaction_id     bigint      NOT NULL DEFAULT txid_current(),
    CONSTRAINT pk_audit_records PRIMARY KEY (recorded_at, audit_record_id),
    CONSTRAINT ck_audit_action_type CHECK (action IN ('INSERT', 'UPDATE', 'DELETE')),
    CONSTRAINT ck_audit_actor_type CHECK (actor_type IN ('USER', 'SERVICE', 'WORKER')),
    CONSTRAINT ck_audit_actor_attribution CHECK (
        (actor_type = 'USER' AND actor_user_id IS NOT NULL AND actor_service_id IS NULL) OR
        (actor_type IN ('SERVICE', 'WORKER') AND actor_user_id IS NULL AND actor_service_id IS NOT NULL)
    )
) PARTITION BY RANGE (recorded_at);
```

### 1.2 Partitioning & Action Vocabulary
1. **Quarterly Partitioning:** Partitioned by calendar quarter (`recorded_at`):
   - `audit.audit_records_y2026_q1`
   - `audit.audit_records_y2026_q2`
   - `audit.audit_records_y2026_q3`
   - `audit.audit_records_y2026_q4`
2. **Action Vocabulary:** The physical database column `action` is restricted by `ck_audit_action_type` strictly to `'INSERT'`, `'UPDATE'`, or `'DELETE'`.
3. **Business Semantics:** Domain-level intent (e.g., `'DEAL.ADVANCE_STAGE'`, `'DOCUMENT.SIGN'`) is stored inside `statement_metadata` JSONB as `{"business_action": "DEAL.ADVANCE_STAGE", "correlation_id": "..."}`.

---

## 2. Four-Layer Immutability Model (D1-HIGH-02)

Trigger-only immutability was evaluated and rejected in Package C as easily bypassed. Audit immutability is enforced through **four defense-in-depth layers** per `C09 §2`:

```mermaid
flowchart TD
    ATTEMPT["Attempted UPDATE or DELETE on audit.audit_records"] --> L1["Layer 1: Privilege Revocation (REVOKE UPDATE, DELETE)"]
    L1 -->|"If privilege check bypassed"| L2["Layer 2: RLS FORCE (No UPDATE/DELETE policy defined)"]
    L2 -->|"If RLS bypassed"| L3["Layer 3: BEFORE Trigger (audit.trg_prevent_audit_modification)"]
    L3 -->|"If trigger disabled"| L4["Layer 4: Schema Ownership (audit_owner non-superuser isolation)"]
    
    L1 -->|"Rejection"| 42501["SQLSTATE 42501 insufficient_privilege"]
    L2 -->|"Rejection"| 42501
    L3 -->|"Rejection"| 42501
    L4 -->|"Rejection"| 42501
```

| Layer | Immutability Mechanism | Enforcement Point | Failure Mode / Defense |
|---|---|---|---|
| **Layer 1** | Privilege Revocation | PostgreSQL Access Control | `UPDATE` and `DELETE` are explicitly revoked from `PUBLIC`, `app_runtime`, `app_readonly_rep`, and `outbox_publisher`. Operation rejected before parsing query plan. |
| **Layer 2** | RLS FORCE Enforcement | Engine Policy Engine | Table runs with `FORCE ROW LEVEL SECURITY`. RLS policies exist only for `SELECT` and `INSERT`. An `UPDATE` or `DELETE` has no permissive policy and is rejected by RLS. |
| **Layer 3** | Immutability Trigger | `BEFORE UPDATE OR DELETE` Trigger | `audit.trg_prevent_audit_modification()` intercepts any update attempt and immediately raises SQLSTATE `42501`. |
| **Layer 4** | Schema Ownership Separation | PostgreSQL Role Catalog | The `audit` schema is owned by `audit_owner`. Application roles do not own the table and cannot alter schema, drop triggers, or disable RLS. |

---

## 3. Python Audit Entry Model & Recorder Contract

```python
from dataclasses import dataclass
from uuid import UUID
from datetime import datetime
from typing import Optional, Dict, Any
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from backend.platform.session.context import TenantContext

@dataclass(frozen=True)
class AuditRecordEntry:
    audit_record_id: UUID
    tenant_id: UUID
    table_schema: str
    table_name: str
    record_id: UUID
    action: str                       # 'INSERT' | 'UPDATE' | 'DELETE'
    actor_type: str                   # 'USER' | 'SERVICE' | 'WORKER'
    actor_user_id: Optional[UUID]
    actor_service_id: Optional[str]
    client_ip: Optional[str]
    client_user_agent: Optional[str]
    statement_metadata: Dict[str, Any]
    before_state: Optional[Dict[str, Any]]
    after_state: Optional[Dict[str, Any]]
    changed_fields: Optional[Dict[str, Any]]
    recorded_at: datetime

class AuditRecorder:
    async def record(self, entry: AuditRecordEntry, session: AsyncSession) -> None:
        """Insert into audit.audit_records respecting exact column & constraint contracts."""
        await session.execute(
            text("""
                INSERT INTO audit.audit_records (
                    audit_record_id, recorded_at, tenant_id, table_schema,
                    table_name, record_id, action, actor_type, actor_user_id,
                    actor_service_id, client_ip, client_user_agent,
                    statement_metadata, before_state, after_state, changed_fields
                ) VALUES (
                    :audit_record_id, :recorded_at, :tenant_id, :table_schema,
                    :table_name, :record_id, :action, :actor_type, :actor_user_id,
                    :actor_service_id, :client_ip, :client_user_agent,
                    :statement_metadata, :before_state, :after_state, :changed_fields
                )
            """),
            {
                "audit_record_id": str(entry.audit_record_id),
                "recorded_at": entry.recorded_at,
                "tenant_id": str(entry.tenant_id),
                "table_schema": entry.table_schema,
                "table_name": entry.table_name,
                "record_id": str(entry.record_id),
                "action": entry.action,
                "actor_type": entry.actor_type,
                "actor_user_id": str(entry.actor_user_id) if entry.actor_user_id else None,
                "actor_service_id": entry.actor_service_id,
                "client_ip": entry.client_ip,
                "client_user_agent": entry.client_user_agent,
                "statement_metadata": json.dumps(entry.statement_metadata),
                "before_state": json.dumps(entry.before_state) if entry.before_state else None,
                "after_state": json.dumps(entry.after_state) if entry.after_state else None,
                "changed_fields": json.dumps(entry.changed_fields) if entry.changed_fields else None,
            }
        )
```
