# RUNBOOK: Accounting Worker Dead Letter Queue (DLQ)

## 1. Overview & Alert Symptoms
- **Associated Alerts:** `AccountingWorkerDLQGrowth`, `AccountingWorkerDLQOldestAge`
- **Severity:** Warning
- **Symptoms:**
  - Events are actively being routed to the DLQ (`rate(accounting_dlq_events_routed_total[5m]) > 0`).
  - Or unhandled events in DLQ exceed age threshold (`accounting_dlq_oldest_event_age_seconds > 14400`, i.e., 4 hours).
  - Poison pill events or unprocessable payloads have exhausted retry policies.

## 2. Likely Causes
1. Malformed event payload (missing required JSON fields, invalid types, unsupported currency).
2. Rule engine execution failure (e.g., zero divisor, unsupported posting rule).
3. Persistent database constraint violation when saving accounting decisions.
4. Downstream dependency failure persisting across all retry attempts (attempt_count >= 5).

## 3. Observational Diagnostics
1. **Query DLQ Metrics:**
   - Active routing rate: `rate(accounting_dlq_events_routed_total[5m])`
   - Current DLQ queue size: `accounting_dlq_events_current`
   - Oldest DLQ event age: `accounting_dlq_oldest_event_age_seconds`
2. **Inspect Subsystem Health:**
   ```bash
   curl -s http://127.0.0.1:8095/health/accounting | jq .dlq
   ```
3. **Check Retry Exhaustion Counter:**
   - `increase(accounting_retries_exhausted_total[1h])`

## 4. Safe Investigation SQL (Read-Only)
```sql
-- Inspect events currently in Dead Letter Queue (processing_state = 'failed' with exhausted retries)
SELECT id, event_type, company_id, attempt_count, last_error, updated_at
FROM accounting.accounting_event
WHERE processing_state = 'failed' AND next_retry_at IS NULL
ORDER BY updated_at ASC
LIMIT 10;
```

## 5. Safe Recovery Procedures
1. **Investigate Root Cause:**
   - Review `last_error` and event payload in the read-only query above.
   - Determine if the failure is due to a code bug, bad rule, or malformed external input.
2. **Bug Fix / Rule Adjustment:**
   - Deploy code/rule fix through normal development lifecycle.
3. **Manual Reprocessing:**
   - Use the approved API endpoint to requeue DLQ events once root cause is resolved:
     ```bash
     curl -X POST http://127.0.0.1:8095/api/v1/accounting/events/{event_id}/reprocess \
          -H "Authorization: Bearer <TOKEN>"
     ```
   - This resets `processing_state = 'new'` and `attempt_count = 0` safely via the orchestrator.

## 6. Prohibited Actions
- DO NOT manually delete rows from `accounting.accounting_event`.
- DO NOT bulk UPDATE `processing_state = 'new'` via raw SQL without understanding failure cause.
- DO NOT discard DLQ events without business team authorization.

## 7. Escalation Criteria
- More than 5 events routed to DLQ in a single 15-minute window.
- Any event in DLQ remaining unhandled for > 24 hours.
