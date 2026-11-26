# RUNBOOK: Accounting Worker Heartbeat Failure

## 1. Overview & Alert Symptoms
- **Associated Alert:** `AccountingWorkerHeartbeatFailure`
- **Severity:** Warning
- **Symptoms:**
  - Prometheus reports sustained lease renewal failures (`rate(accounting_lease_renewal_failures_total[5m]) > 0.05`).
  - Or heartbeat task cancellations detected (`increase(accounting_heartbeat_cancellations_total[5m]) > 0`).
  - Workers are unable to extend active leases before TTL (300s) expires.

## 2. Likely Causes
1. Processing thread blocked or event handler taking longer than `MAX_RENEWALS` (default 5 renewals x 60s = 300s).
2. Database write latency or transaction contention on `UPDATE accounting_event SET lease_expires_at = ... WHERE id = $1 AND version = $2`.
3. Optimistic concurrency version mismatch (`fencing_mismatches_total`), indicating another worker reclaimed the lease.
4. Network partition between worker and PostgreSQL.

## 3. Observational Diagnostics
1. **Query Lease Renewal Metrics:**
   - Failure rate by reason: `sum(rate(accounting_lease_renewal_failures_total[5m])) by (reason)`
   - Heartbeat cancellations: `rate(accounting_heartbeat_cancellations_total[5m])`
   - Fencing token mismatches: `rate(accounting_fencing_mismatches_total[5m])`
2. **Inspect Subsystem Health Endpoint:**
   ```bash
   curl -s http://127.0.0.1:8095/health/accounting | jq .leases
   ```
3. **Check Database Query Latency:**
   - `histogram_quantile(0.95, sum(rate(accounting_db_query_duration_seconds_bucket{operation="renew"}[5m])) by (le))`

## 4. Safe Investigation SQL (Read-Only)
```sql
-- Check events with near-expired leases
SELECT id, processing_state, worker_id, version, lease_expires_at, now() AS current_db_time
FROM accounting.accounting_event
WHERE processing_state IN ('recognizing', 'deciding')
  AND lease_expires_at < now() + interval '60 seconds';

-- Check for lock contention on accounting tables
SELECT pid, mode, granted, query_start, query
FROM pg_locks l
JOIN pg_stat_activity a ON l.pid = a.pid
WHERE a.query ILIKE '%accounting_event%';
```

## 5. Safe Recovery Procedures
1. If heartbeat failures are caused by slow external recognition/decision computation:
   - Identify which event types are exceeding the 300s TTL.
   - Workers automatically abort cancelled tasks via `asyncio.CancelledError`; lease expiry reaper will reclaim the event safely.
2. If failures are caused by PostgreSQL connection pool starvation:
   - Verify active worker connections vs max allowed.
   - Staging DB pool settings can be adjusted in configuration.

## 6. Prohibited Actions
- DO NOT manually update `lease_expires_at` in the database.
- DO NOT disable heartbeat checks or change fencing logic in production.
- DO NOT force-kill worker processes while database transactions are in progress.

## 7. Escalation Criteria
- Sustained renewal failure rate exceeding 1 failure/s for > 15 minutes.
- More than 10 events simultaneously cancelled due to heartbeat ceilings within 1 hour.
