# RUNBOOK: Accounting Worker Database Errors

## 1. Overview & Alert Symptoms
- **Associated Alert:** `AccountingWorkerDatabaseErrors`
- **Severity:** Critical
- **Symptoms:**
  - Rate of database-attributed errors exceeds threshold (`rate(accounting_events_failed_total{reason="database_error"}[5m]) > 0.1`).
  - Or unhandled exceptions caught at supervisor loop boundary (`rate(accounting_worker_unhandled_exceptions_total[5m]) > 0.05`).
  - Event processing fails or workers cannot claim/commit transactions.

## 2. Likely Causes
1. PostgreSQL server unreachable, connection refused, or unix socket inaccessible.
2. AsyncPG connection pool exhausted (`accounting_db_pool_connections_active == accounting_db_pool_connections_max`).
3. Query timeouts or deadlocks during batch claim (`SELECT FOR UPDATE SKIP LOCKED`).
4. Schema mismatch or missing database migration.

## 3. Observational Diagnostics
1. **Query Database Metrics:**
   - Database error rate: `job:accounting_database_errors:rate5m`
   - Unhandled exceptions: `sum(rate(accounting_worker_unhandled_exceptions_total[5m])) by (loop)`
   - DB query duration p95: `histogram_quantile(0.95, sum(rate(accounting_db_query_duration_seconds_bucket[5m])) by (le, operation))`
   - Pool utilization: `accounting_db_pool_connections_active / accounting_db_pool_connections_max`
2. **Check PostgreSQL Process & Logs:**
   ```bash
   ps aux | grep postgres
   # Verify unix socket and port connectivity
   pg_isready -h /tmp/hermes-p03-pg-GedB/sock -p 55450
   ```
3. **Inspect Subsystem Health:**
   ```bash
   curl -s http://127.0.0.1:8095/health/accounting | jq .database
   ```

## 4. Safe Investigation SQL (Read-Only)
```sql
-- Check for blocked or long-running queries
SELECT pid, usename, client_addr, state, now() - query_start AS duration, query
FROM pg_stat_activity
WHERE state != 'idle' AND query ILIKE '%accounting%'
ORDER BY duration DESC;

-- Check total active connections
SELECT count(*), state FROM pg_stat_activity GROUP BY state;
```

## 5. Safe Recovery Procedures
1. If PostgreSQL server is down or socket unavailable:
   - Restart the staging PostgreSQL service and verify listen ports.
   - Workers will retry connecting with exponential backoff.
2. If connection pool is exhausted:
   - Identify hanging queries holding pool connections.
   - Adjust pool size in staging configuration if throughput demands require it.
3. If errors stem from schema/migration mismatch:
   - Verify that all Alembic migrations up to head are applied on the staging database.

## 6. Prohibited Actions
- DO NOT restart PostgreSQL in production without database administrator sign-off.
- DO NOT manually drop indexes or modify table constraints.
- DO NOT alter connection parameters in production `.env` files.

## 7. Escalation Criteria
- Complete database outage lasting > 5 minutes.
- Unresolvable connection pool leaks causing all supervisor loops to enter `blocked` state.
