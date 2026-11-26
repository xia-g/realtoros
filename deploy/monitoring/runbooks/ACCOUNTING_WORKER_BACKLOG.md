# RUNBOOK: Accounting Worker Backlog Growth & Latency

## 1. Overview & Alert Symptoms
- **Associated Alerts:** `AccountingWorkerBacklogGrowth`, `AccountingWorkerHighProcessingLatency`
- **Severity:** Warning
- **Symptoms:**
  - Total pending events in accounting queues exceeds 500 (`sum(accounting_backlog_events) > 500`) for > 10 minutes.
  - Or 95th percentile event processing duration exceeds 5 seconds (`histogram_quantile(0.95, ...) > 5.0`).
  - Event ingestion rate outpaces worker processing capacity.

## 2. Likely Causes
1. Sudden burst of upstream event creation (e.g. bulk batch import, high-volume deal closing surge).
2. Worker processing throughput degraded due to slow database queries or lock contention.
3. Insufficient worker concurrency (batch size or worker count too small for current load).
4. Long external API calls or synchronous dependencies in recognition/decision engines.

## 3. Observational Diagnostics
1. **Query Backlog & Latency Metrics:**
   - Backlog by queue: `accounting_backlog_events`
   - Oldest unhandled event age: `accounting_backlog_oldest_event_age_seconds`
   - Processing throughput: `job:accounting_events_processed:rate5m`
   - Processing latency p95/p99: `histogram_quantile(0.95, sum(rate(accounting_event_processing_duration_seconds_bucket[5m])) by (le, stage))`
   - Drain cycle frequency: `rate(accounting_backlog_drain_cycles_total[5m])`
2. **Inspect Subsystem Health:**
   ```bash
   curl -s http://127.0.0.1:8095/health/accounting | jq .backlog
   ```

## 4. Safe Investigation SQL (Read-Only)
```sql
-- Check event queue distribution and oldest event
SELECT processing_state, count(*), min(created_at) AS oldest_created, max(created_at) AS newest_created
FROM accounting.accounting_event
WHERE processing_state IN ('new', 'ready_for_decision', 'retry_eligible')
GROUP BY processing_state;

-- Check ingestion rate in the last 15 minutes
SELECT date_trunc('minute', created_at) AS minute, count(*)
FROM accounting.accounting_event
WHERE created_at > now() - interval '15 minutes'
GROUP BY 1 ORDER BY 1 DESC;
```

## 5. Safe Recovery Procedures
1. Verify workers are draining at maximum batch capacity:
   - Check `accounting_backlog_drain_cycles_total` is incrementing.
   - If workers are draining continuously, wait for the surge to clear naturally.
2. If processing latency is elevated:
   - Identify whether the bottleneck is in `recognition` or `decision` stage.
   - Check PostgreSQL I/O and query plans for `claim_events` and posting rules.
3. If sustained backlog persists under normal load:
   - Plan tuning of `BATCH_SIZE` or worker parallelism in a subsequent authorized phase (P4-04).

## 6. Prohibited Actions
- DO NOT discard or bulk-delete events to reduce backlog numbers.
- DO NOT bypass recognition or decision logic directly in the database.
- DO NOT increase worker parallelism in production without capacity and concurrency validation.

## 7. Escalation Criteria
- Backlog exceeds 2,000 events or oldest event age exceeds 2 hours.
- Processing latency p95 sustained above 15 seconds.
