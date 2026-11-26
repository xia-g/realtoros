# RUNBOOK: Accounting Worker Retry Exhaustion

## 1. Overview & Alert Symptoms
- **Associated Alert:** `AccountingWorkerRetryExhaustion`
- **Severity:** Warning
- **Symptoms:**
  - Events have exhausted maximum allowed retries and transitioned to DLQ (`increase(accounting_retries_exhausted_total[5m]) > 0`).
  - Worker retry loops have repeatedly attempted to process failed events with exponential backoff and failed all 5 attempts.

## 2. Likely Causes
1. Systematic bug or unhandled edge case in event payload parsing or posting rule logic.
2. Persistent data inconsistency (e.g. referenced company, account, or document record missing).
3. Repeated database constraint or foreign key violations on output decision inserts.
4. Downstream ledger integration failure persisting across multiple retry intervals.

## 3. Observational Diagnostics
1. **Query Retry Metrics:**
   - Retries attempted: `rate(accounting_retries_attempted_total[5m])`
   - Retries exhausted: `increase(accounting_retries_exhausted_total[5m])`
   - Failures by reason: `sum(rate(accounting_events_failed_total[5m])) by (reason)`
   - DLQ total count: `accounting_dlq_events_current`
2. **Inspect Subsystem Health:**
   ```bash
   curl -s http://127.0.0.1:8095/health/accounting | jq .retries
   ```

## 4. Safe Investigation SQL (Read-Only)
```sql
-- Find events that recently exhausted retries (attempt_count >= 5)
SELECT id, event_type, company_id, attempt_count, last_error, updated_at
FROM accounting.accounting_event
WHERE attempt_count >= 5 AND processing_state = 'failed'
ORDER BY updated_at DESC
LIMIT 10;

-- Check error distribution among exhausted events
SELECT last_error, count(*)
FROM accounting.accounting_event
WHERE attempt_count >= 5 AND processing_state = 'failed'
GROUP BY last_error
ORDER BY count(*) DESC;
```

## 5. Safe Recovery Procedures
1. Extract the error patterns and payload schemas from the read-only queries above.
2. Reproduce the failure in an isolated staging test environment with synthetic data.
3. Once the root cause is resolved and patched:
   - Use the authorized DLQ reprocess endpoint to requeue the affected events:
     ```bash
     curl -X POST http://127.0.0.1:8095/api/v1/accounting/events/{event_id}/reprocess \
          -H "Authorization: Bearer <TOKEN>"
     ```
   - Verify that the events successfully process to `done`.

## 6. Prohibited Actions
- DO NOT manually reset `attempt_count = 0` in production database without addressing the underlying defect.
- DO NOT disable retry limits or configure infinite retries.
- DO NOT delete exhausted events from the database.

## 7. Escalation Criteria
- More than 10 events exhausting retries within 1 hour.
- Any retry exhaustion indicating corrupted ledger balances or financial discrepancies.
