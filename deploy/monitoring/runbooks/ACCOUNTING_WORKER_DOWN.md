# RUNBOOK: Accounting Worker Down or Health Degraded

## 1. Overview & Alert Symptoms
- **Associated Alerts:** `AccountingWorkerTargetDown`, `AccountingWorkerHealthDegraded`
- **Severity:** Critical
- **Symptoms:**
  - Prometheus reports `up{job="realtoros-accounting-workers-staging"} == 0` for > 1 minute.
  - Or `accounting_worker_health_status{status="degraded"} == 1` or `{status="blocked"} == 1`.
  - Supervisor loops are halted, event processing has stopped, or HTTP endpoint is unreachable.

## 2. Likely Causes
1. Accounting worker background process or host supervisor terminated unexpectedly (OOM, SIGKILL, unhandled exception).
2. Database connectivity failure preventing supervisor health checks or loop execution.
3. Supervisor exceeded crash threshold (3 crashes within 300 seconds), causing automatic quarantine/backoff.
4. Port binding or reverse-proxy routing failure preventing `/metrics` scraping.

## 3. Observational Diagnostics
1. **Check Process Status:**
   ```bash
   ps aux | grep -E "supervisor|uvicorn|accounting"
   ```
2. **Inspect Subsystem Health Endpoint:**
   ```bash
   curl -s http://127.0.0.1:8095/health/accounting | jq .
   ```
3. **Query Prometheus Metrics:**
   - Target status: `up{job="realtoros-accounting-workers-staging"}`
   - Health status: `accounting_worker_health_status`
   - Loop states: `accounting_worker_up`
   - Recent crashes: `accounting_worker_crashes_window_current`
   - Last poll timestamp: `time() - accounting_worker_last_poll_timestamp_seconds`

## 4. Safe Investigation SQL (Read-Only)
Run against the staging database to verify worker lease state:
```sql
-- Check in-flight active leases
SELECT id, processing_state, worker_id, lease_expires_at, updated_at
FROM accounting.accounting_event
WHERE processing_state IN ('recognizing', 'deciding')
ORDER BY lease_expires_at ASC;

-- Check supervisor recent heartbeat / state
SELECT id, status, updated_at
FROM accounting.accounting_batch
ORDER BY updated_at DESC
LIMIT 5;
```

## 5. Safe Recovery Procedures
1. If the process crashed due to transient OOM or host issue:
   - Verify supervisor logs for stack traces.
   - Start the dedicated worker process in staging with proper environment configuration.
2. If the health status is `degraded` due to database connection loss:
   - Check PostgreSQL status and connection limits.
   - Once DB connectivity is restored, the supervisor self-recovers on next poll cycle.
3. If the health status is `blocked` due to crash loop backoff:
   - Inspect the root cause exception in logs.
   - Verify that all database migrations are applied.

## 6. Prohibited Actions
- DO NOT execute UPDATE/DELETE statements directly on `accounting_event` or `accounting_decision` without authorization.
- DO NOT restart production services (`realtoros-api.service`).
- DO NOT manually truncate database tables or reset sequences.

## 7. Escalation Criteria
- If the supervisor process cannot connect to the database after 5 minutes, escalate to Infrastructure / DBA team.
- If repeated crashes occur on specific event schemas, escalate to Core Backend Engineering with log traces.
