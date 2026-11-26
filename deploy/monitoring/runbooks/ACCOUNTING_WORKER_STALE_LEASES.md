# RUNBOOK: Accounting Worker Stale Lease Surge

## 1. Overview & Alert Symptoms
- **Associated Alert:** `AccountingWorkerStaleLeaseSurge`
- **Severity:** Warning
- **Symptoms:**
  - Abnormal surge in expired worker leases (`rate(accounting_leases_expired_total[5m]) > 0.1`).
  - Stale lease reaper loop is actively reclaiming abandoned or timed-out leases.
  - Events are being reclaimed and returned to `new` or `ready_for_decision` state.

## 2. Likely Causes
1. Worker process killed abruptly (e.g. OOM, host preemption, SIGKILL) without graceful shutdown.
2. Long-running or hanging synchronous calls blocking worker event loop.
3. Database lease heartbeat queries timing out or failing repeatedly.
4. Heavy database CPU or I/O load causing worker event loops to starve.

## 3. Observational Diagnostics
1. **Query Lease Expiration Metrics:**
   - Lease expiry rate: `job:accounting_leases_expired:rate5m`
   - Active leases: `sum(accounting_leases_active_current) by (stage)`
   - Fencing mismatches: `rate(accounting_fencing_mismatches_total[5m])`
   - Lease renewal failures: `sum(rate(accounting_lease_renewal_failures_total[5m])) by (reason)`
2. **Inspect Subsystem Health:**
   ```bash
   curl -s http://127.0.0.1:8095/health/accounting | jq .leases
   ```
3. **Check Worker Restarts:**
   - `increase(accounting_worker_restarts_total[1h])`

## 4. Safe Investigation SQL (Read-Only)
```sql
-- Check events currently expired but not yet reclaimed
SELECT id, processing_state, worker_id, lease_expires_at, now() AS current_time,
       now() - lease_expires_at AS expired_by
FROM accounting.accounting_event
WHERE processing_state IN ('recognizing', 'deciding')
  AND lease_expires_at < now()
ORDER BY lease_expires_at ASC;

-- Check events that were recently reclaimed
SELECT id, processing_state, worker_id, updated_at
FROM accounting.accounting_event
WHERE updated_at > now() - interval '15 minutes'
  AND processing_state IN ('new', 'ready_for_decision')
ORDER BY updated_at DESC
LIMIT 10;
```

## 5. Safe Recovery Procedures
1. Verify if the stale lease reaper loop is running:
   - Check `accounting_worker_up{loop="stale_leases"} == 1`.
   - The reaper will automatically recover abandoned events every 60 seconds.
2. If stale leases are caused by worker crashes:
   - Inspect worker application logs around the time of lease assignment.
   - Address memory leaks or unhandled exceptions in the processing pipeline.
3. If caused by DB latency:
   - Check PostgreSQL load and optimize slow concurrent transactions.

## 6. Prohibited Actions
- DO NOT manually update `processing_state` or `worker_id` via arbitrary SQL scripts.
- DO NOT artificially inflate `LEASE_DURATION_SECONDS` beyond safe operational bounds without architectural review.
- DO NOT disable the stale leases loop.

## 7. Escalation Criteria
- Stale lease expiry rate sustained above 0.5 leases/s for > 15 minutes.
- Events cycling through stale lease reclamation multiple times without progressing.
