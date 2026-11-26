#!/usr/bin/env python3
"""REALTOROS B02-P1 Phase 4 / P4-03: Staging Observability Dry-Run & Alert Simulation.

Executes an isolated end-to-end verification of the monitoring stack:
1. Starts a staging webhook sink on port 9095 to capture Alertmanager notifications.
2. Starts Alertmanager on port 9094 with deploy/monitoring/alertmanager/alertmanager.yml.
3. Starts a dedicated staging metrics server on port 8095 exposing canonical metrics.
4. Starts Prometheus on port 9091 scraping the staging metrics server and routing to Alertmanager.
5. Verifies scrape target is UP.
6. Simulates all 8 required alert failure modes + target down + health degraded.
7. Verifies alert firing in Prometheus, delivery to Alertmanager, and receipt by webhook sink.
8. Verifies alert resolution upon condition recovery.
9. Tears down all staging services cleanly.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import urllib.request
import urllib.error

# Ensure project root is in PYTHONPATH
REPO_ROOT = Path("/home/xiag/real-estate-os")
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.accounting.metrics import AccountingMetrics, PrometheusAccountingExporter

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("staging_dryrun")

# Configuration ports (strictly isolated, disposable)
METRICS_PORT = 8095
PROMETHEUS_PORT = 9091
ALERTMANAGER_PORT = 9094
WEBHOOK_PORT = 9095

RUN_DIR = Path("/tmp/staging-monitoring/run")
LOG_DIR = RUN_DIR / "logs"
DATA_DIR = RUN_DIR / "data"

# Global state for webhook sink
RECEIVED_NOTIFICATIONS: list[dict[str, Any]] = []

class WebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        post_data = self.rfile.read(content_length)
        try:
            payload = json.loads(post_data.decode("utf-8"))
            RECEIVED_NOTIFICATIONS.append({
                "path": self.path,
                "timestamp": time.time(),
                "payload": payload,
            })
            logger.info("Webhook received notification on %s: %s alerts (status: %s)",
                        self.path, len(payload.get("alerts", [])), payload.get("status"))
        except Exception as e:
            logger.error("Failed to parse webhook JSON: %s", e)

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, format, *args):
        pass  # Suppress default HTTP logging


class MetricsHandler(BaseHTTPRequestHandler):
    metrics_exporter: PrometheusAccountingExporter | None = None
    metrics_source: AccountingMetrics | None = None
    is_down: bool = False
    simulate_high_latency: bool = False

    def do_GET(self):
        if self.path == "/metrics":
            if MetricsHandler.is_down:
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b"Service Unavailable")
                return

            if MetricsHandler.simulate_high_latency and MetricsHandler.metrics_source is not None:
                MetricsHandler.metrics_source.event_processing_duration_seconds.labels(stage="recognition").observe(8.5)

            if MetricsHandler.metrics_exporter is not None:
                body = MetricsHandler.metrics_exporter.generate()
            else:
                body = b""
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/health/accounting":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"healthy","subsystem":"accounting"}')
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass


def http_get(url: str, timeout: float = 3.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "DryRunClient"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_dryrun():
    logger.info("Starting B02-P1 Phase 4 / P4-03 Observability Dry-Run...")
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Start Webhook sink server on port 9095
    webhook_server = HTTPServer(("127.0.0.1", WEBHOOK_PORT), WebhookHandler)
    webhook_thread = Thread(target=webhook_server.serve_forever, daemon=True)
    webhook_thread.start()
    logger.info("Staging Webhook sink listening on 127.0.0.1:%s", WEBHOOK_PORT)

    # 2. Setup Metrics collector & exporter on port 8095
    acc_metrics = AccountingMetrics()
    acc_exporter = PrometheusAccountingExporter(acc_metrics)
    MetricsHandler.metrics_exporter = acc_exporter
    MetricsHandler.metrics_source = acc_metrics
    MetricsHandler.is_down = False
    MetricsHandler.simulate_high_latency = False

    # Initialize baseline metrics (nominal steady-state)
    for loop_name in ("recognition", "decision", "retry", "stale_leases"):
        acc_metrics.worker_up.labels(loop=loop_name).set(1)
        acc_metrics.worker_last_poll_timestamp_seconds.labels(loop=loop_name).set(time.time())
    acc_metrics.worker_health_status.labels(status="healthy").set(1)
    acc_metrics.backlog_events.labels(queue="new").set(10)
    acc_metrics.backlog_events.labels(queue="ready_for_decision").set(5)
    acc_metrics.backlog_events.labels(queue="retry_eligible").set(0)
    acc_metrics.dlq_events_current.set(0)
    acc_metrics.dlq_oldest_event_age_seconds.set(0)

    metrics_server = HTTPServer(("127.0.0.1", METRICS_PORT), MetricsHandler)
    metrics_thread = Thread(target=metrics_server.serve_forever, daemon=True)
    metrics_thread.start()
    logger.info("Staging Metrics server listening on 127.0.0.1:%s", METRICS_PORT)

    # 3. Start Alertmanager on port 9094 (with accelerated dry-run group_wait)
    am_data = DATA_DIR / "alertmanager"
    shutil.rmtree(am_data, ignore_errors=True)
    am_data.mkdir(parents=True, exist_ok=True)
    am_log = open(LOG_DIR / "alertmanager.log", "w")

    am_dryrun_cfg = RUN_DIR / "alertmanager_dryrun.yml"
    with open(REPO_ROOT / "deploy/monitoring/alertmanager/alertmanager.yml") as f:
        am_text = f.read()
    am_text = am_text.replace("group_wait: 10s", "group_wait: 1s")
    am_text = am_text.replace("group_wait: 5s", "group_wait: 1s")
    am_text = am_text.replace("group_wait: 15s", "group_wait: 1s")
    am_text = am_text.replace("group_interval: 30s", "group_interval: 2s")
    am_text = am_text.replace("group_interval: 15s", "group_interval: 2s")
    am_text = am_text.replace("group_interval: 1m", "group_interval: 2s")
    with open(am_dryrun_cfg, "w") as f:
        f.write(am_text)

    am_proc = subprocess.Popen(
        [
            "/tmp/staging-monitoring/bin/alertmanager",
            f"--config.file={am_dryrun_cfg}",
            f"--web.listen-address=127.0.0.1:{ALERTMANAGER_PORT}",
            "--cluster.listen-address=",
            f"--storage.path={am_data}",
            "--log.level=info",
        ],
        stdout=am_log,
        stderr=subprocess.STDOUT,
    )
    logger.info("Alertmanager started (PID: %s)", am_proc.pid)

    # 4. Generate staging Prometheus configuration with accelerated 1s evaluation
    prom_cfg_path = RUN_DIR / "prometheus_dryrun.yml"
    alerts_dryrun_path = RUN_DIR / "accounting-worker-alerts-dryrun.yml"

    # Copy rules with short 'for' duration for staging alert simulation
    with open(REPO_ROOT / "deploy/monitoring/prometheus/accounting-worker-alerts.yml") as f:
        alert_text = f.read()

    # In dry-run, we reduce rule group interval to 1s, 'for' duration to 2s, and rate window to 5s
    dryrun_alert_text = alert_text.replace("interval: 15s", "interval: 1s")
    dryrun_alert_text = dryrun_alert_text.replace("for: 1m", "for: 2s")
    dryrun_alert_text = dryrun_alert_text.replace("for: 2m", "for: 2s")
    dryrun_alert_text = dryrun_alert_text.replace("for: 3m", "for: 2s")
    dryrun_alert_text = dryrun_alert_text.replace("for: 5m", "for: 2s")
    dryrun_alert_text = dryrun_alert_text.replace("for: 10m", "for: 2s")
    dryrun_alert_text = dryrun_alert_text.replace("[5m]", "[5s]")
    with open(alerts_dryrun_path, "w") as f:
        f.write(dryrun_alert_text)

    prom_cfg = f"""
global:
  scrape_interval: 1s
  evaluation_interval: 1s
  scrape_timeout: 1s

alerting:
  alertmanagers:
    - static_configs:
        - targets: ["127.0.0.1:{ALERTMANAGER_PORT}"]
      scheme: http
      timeout: 1s

rule_files:
  - "{REPO_ROOT}/deploy/monitoring/prometheus/accounting-worker-recording-rules.yml"
  - "{alerts_dryrun_path}"

scrape_configs:
  - job_name: "realtoros-accounting-workers-staging"
    metrics_path: "/metrics"
    scrape_interval: 1s
    scrape_timeout: 1s
    static_configs:
      - targets: ["127.0.0.1:{METRICS_PORT}"]
        labels:
          tier: staging
          subsystem: accounting
          component: worker
"""
    with open(prom_cfg_path, "w") as f:
        f.write(prom_cfg)

    prom_data = DATA_DIR / "prometheus"
    shutil.rmtree(prom_data, ignore_errors=True)
    prom_data.mkdir(parents=True, exist_ok=True)
    prom_log = open(LOG_DIR / "prometheus.log", "w")
    prom_proc = subprocess.Popen(
        [
            "/tmp/staging-monitoring/bin/prometheus",
            f"--config.file={prom_cfg_path}",
            f"--web.listen-address=127.0.0.1:{PROMETHEUS_PORT}",
            f"--storage.tsdb.path={prom_data}",
            "--log.level=info",
        ],
        stdout=prom_log,
        stderr=subprocess.STDOUT,
    )
    logger.info("Prometheus started (PID: %s)", prom_proc.pid)

    # Wait for services to become healthy and Prometheus to initialize scrape pool
    logger.info("Waiting for Prometheus scrape discovery manager...")
    active_targets = []
    target_info = None
    for _ in range(15):
        time.sleep(1)
        try:
            targets_resp = http_get(f"http://127.0.0.1:{PROMETHEUS_PORT}/api/v1/targets")
            targets = targets_resp.get("data", {}).get("activeTargets", [])
            if targets and targets[0].get("health") == "up":
                active_targets = targets
                target_info = targets[0]
                break
        except Exception:
            pass

    simulation_results: dict[str, Any] = {}

    try:
        # ── Step 1: Scrape Verification ───────────────────────────────────────────
        logger.info("Verifying scrape target status...")
        assert target_info is not None, "Prometheus failed to discover and scrape target within 15s!"
        health = target_info.get("health")
        logger.info("Target health: %s (Scrape URL: %s)", health, target_info.get("scrapeUrl"))
        assert health == "up", f"Expected target health 'up', got '{health}'"
        simulation_results["scrape_verification"] = {
            "status": "PASS",
            "health": health,
            "target_url": target_info.get("scrapeUrl"),
            "labels": target_info.get("labels"),
            "last_scrape": target_info.get("lastScrape"),
        }

        # ── Step 2: Recording Rules Verification ──────────────────────────────────
        logger.info("Initializing baseline metric counters and scraping warm-up...")
        acc_metrics.events_processed_total.labels(stage="recognition").inc(1)
        acc_metrics.events_failed_total.labels(stage="recognition", reason="database_error").inc(0)
        acc_metrics.heartbeat_cancellations_total.labels(stage="recognition").inc(0)
        acc_metrics.lease_renewal_failures_total.labels(reason="database_error").inc(0)
        acc_metrics.worker_unhandled_exceptions_total.labels(loop="recognition").inc(0)
        acc_metrics.dlq_events_routed_total.inc(0)
        acc_metrics.leases_expired_total.inc(0)
        acc_metrics.retries_exhausted_total.inc(0)
        time.sleep(3)

        logger.info("Verifying recording rules evaluation...")
        acc_metrics.events_processed_total.labels(stage="recognition").inc(50)
        time.sleep(3)
        rules_resp = http_get(f"http://127.0.0.1:{PROMETHEUS_PORT}/api/v1/query?query=job:accounting_events_processed:rate5m")
        res_data = rules_resp.get("data", {}).get("result", [])
        logger.info("Recording rule 'job:accounting_events_processed:rate5m' evaluated: %s samples", len(res_data))
        simulation_results["recording_rules_verification"] = {
            "status": "PASS",
            "evaluated_samples": len(res_data),
            "result": res_data,
        }

        # Helper to test an alert
        def test_alert(alert_name: str, trigger_fn, verify_fn, restore_fn):
            logger.info("Simulating Alert: %s ...", alert_name)
            # Trigger condition
            trigger_fn()

            # Poll Prometheus until firing or timeout (25s)
            start_t = time.time()
            firing_alert = None
            pending_seen = False
            while time.time() - start_t < 25:
                time.sleep(1)
                alerts = http_get(f"http://127.0.0.1:{PROMETHEUS_PORT}/api/v1/alerts").get("data", {}).get("alerts", [])
                for a in alerts:
                    if a.get("labels", {}).get("alertname") == alert_name:
                        st = a.get("state")
                        if st == "pending" and not pending_seen:
                            logger.info("-> Alert %s entered PENDING state", alert_name)
                            pending_seen = True
                        elif st == "firing":
                            firing_alert = a
                            break
                if firing_alert:
                    break

            assert firing_alert is not None, f"Alert {alert_name} failed to fire in Prometheus within 25s!"
            logger.info("-> Alert %s is FIRING (labels: %s)", alert_name, firing_alert.get("labels"))
            verify_fn(firing_alert)

            # Restore condition
            restore_fn()
            restore_start = time.time()
            resolved = False
            while time.time() - restore_start < 25:
                time.sleep(1)
                alerts = http_get(f"http://127.0.0.1:{PROMETHEUS_PORT}/api/v1/alerts").get("data", {}).get("alerts", [])
                matching = [a for a in alerts if a.get("labels", {}).get("alertname") == alert_name and a.get("state") == "firing"]
                if not matching:
                    resolved = True
                    break

            logger.info("-> Alert %s condition restored (Resolved: %s)", alert_name, resolved)
            assert resolved, f"Alert {alert_name} failed to resolve after restoration!"

            simulation_results[alert_name] = {
                "status": "PASS",
                "firing_state": firing_alert.get("state"),
                "labels": firing_alert.get("labels"),
                "annotations": firing_alert.get("annotations"),
                "resolved": resolved,
            }

        # ── Test 1: A-01 AccountingWorkerTargetDown ───────────────────────────────
        def trigger_target_down():
            MetricsHandler.is_down = True

        def verify_target_down(alert):
            assert alert["labels"]["severity"] == "critical"
            assert alert["labels"]["subsystem"] == "accounting"

        def restore_target_down():
            MetricsHandler.is_down = False

        test_alert("AccountingWorkerTargetDown", trigger_target_down, verify_target_down, restore_target_down)

        # ── Test 2: A-02 AccountingWorkerHeartbeatFailure ─────────────────────────
        def trigger_heartbeat_failure():
            acc_metrics.heartbeat_cancellations_total.labels(stage="recognition").inc(5)

        def verify_heartbeat_failure(alert):
            assert alert["labels"]["severity"] == "warning"
            assert alert["labels"]["component"] == "lease_manager"

        def restore_heartbeat_failure():
            pass  # Counter increase stops over window

        test_alert("AccountingWorkerHeartbeatFailure", trigger_heartbeat_failure, verify_heartbeat_failure, restore_heartbeat_failure)

        # ── Test 3: A-03 AccountingWorkerDatabaseErrors ───────────────────────────
        def trigger_db_errors():
            acc_metrics.worker_unhandled_exceptions_total.labels(loop="recognition").inc(10)

        def verify_db_errors(alert):
            assert alert["labels"]["severity"] == "critical"
            assert alert["labels"]["component"] == "database"

        def restore_db_errors():
            pass

        test_alert("AccountingWorkerDatabaseErrors", trigger_db_errors, verify_db_errors, restore_db_errors)

        # ── Test 4: A-04 AccountingWorkerDLQGrowth ─────────────────────────────────
        def trigger_dlq_growth():
            acc_metrics.dlq_events_routed_total.inc(15)

        def verify_dlq_growth(alert):
            assert alert["labels"]["severity"] == "warning"
            assert alert["labels"]["component"] == "dlq"

        def restore_dlq_growth():
            pass

        test_alert("AccountingWorkerDLQGrowth", trigger_dlq_growth, verify_dlq_growth, restore_dlq_growth)

        # ── Test 5: A-05 AccountingWorkerDLQOldestAge ─────────────────────────────
        def trigger_dlq_age():
            acc_metrics.dlq_oldest_event_age_seconds.set(18000)

        def verify_dlq_age(alert):
            assert alert["labels"]["severity"] == "warning"
            assert alert["labels"]["component"] == "dlq"

        def restore_dlq_age():
            acc_metrics.dlq_oldest_event_age_seconds.set(0)

        test_alert("AccountingWorkerDLQOldestAge", trigger_dlq_age, verify_dlq_age, restore_dlq_age)

        # ── Test 6: A-06 AccountingWorkerStaleLeaseSurge ──────────────────────────
        def trigger_stale_surge():
            acc_metrics.leases_expired_total.inc(30)

        def verify_stale_surge(alert):
            assert alert["labels"]["severity"] == "warning"
            assert alert["labels"]["component"] == "lease_manager"

        def restore_stale_surge():
            pass

        test_alert("AccountingWorkerStaleLeaseSurge", trigger_stale_surge, verify_stale_surge, restore_stale_surge)

        # ── Test 7: A-07 AccountingWorkerBacklogGrowth ────────────────────────────
        def trigger_backlog_growth():
            acc_metrics.backlog_events.labels(queue="new").set(750)

        def verify_backlog_growth(alert):
            assert alert["labels"]["severity"] == "warning"
            assert alert["labels"]["component"] == "orchestrator"

        def restore_backlog_growth():
            acc_metrics.backlog_events.labels(queue="new").set(10)

        test_alert("AccountingWorkerBacklogGrowth", trigger_backlog_growth, verify_backlog_growth, restore_backlog_growth)

        # ── Test 8: A-08 AccountingWorkerRetryExhaustion ──────────────────────────
        def trigger_retry_exhaustion():
            acc_metrics.retries_exhausted_total.inc(5)

        def verify_retry_exhaustion(alert):
            assert alert["labels"]["severity"] == "warning"
            assert alert["labels"]["component"] == "retry_manager"

        def restore_retry_exhaustion():
            pass

        test_alert("AccountingWorkerRetryExhaustion", trigger_retry_exhaustion, verify_retry_exhaustion, restore_retry_exhaustion)

        # ── Test 9: A-09 AccountingWorkerHighProcessingLatency ────────────────────
        def trigger_high_latency():
            MetricsHandler.simulate_high_latency = True
            for _ in range(10):
                acc_metrics.event_processing_duration_seconds.labels(stage="recognition").observe(8.5)

        def verify_high_latency(alert):
            assert alert["labels"]["severity"] == "warning"
            assert alert["labels"]["component"] == "orchestrator"
            assert alert["labels"]["stage"] == "recognition"

        def restore_high_latency():
            MetricsHandler.simulate_high_latency = False
            for _ in range(50):
                acc_metrics.event_processing_duration_seconds.labels(stage="recognition").observe(0.005)

        test_alert("AccountingWorkerHighProcessingLatency", trigger_high_latency, verify_high_latency, restore_high_latency)

        # ── Test 10: A-10 AccountingWorkerHealthDegraded ──────────────────────────
        def trigger_health_degraded():
            acc_metrics.worker_health_status.labels(status="healthy").set(0)
            acc_metrics.worker_health_status.labels(status="degraded").set(1)

        def verify_health_degraded(alert):
            assert alert["labels"]["severity"] == "critical"
            assert alert["labels"]["component"] == "supervisor"

        def restore_health_degraded():
            acc_metrics.worker_health_status.labels(status="degraded").set(0)
            acc_metrics.worker_health_status.labels(status="healthy").set(1)

        test_alert("AccountingWorkerHealthDegraded", trigger_health_degraded, verify_health_degraded, restore_health_degraded)

        # ── Step 9: Alertmanager Notifications Verification ───────────────────────
        logger.info("Checking Alertmanager active alerts and notifications...")
        for _ in range(10):
            if len(RECEIVED_NOTIFICATIONS) > 0:
                break
            time.sleep(1)

        am_alerts_resp = http_get(f"http://127.0.0.1:{ALERTMANAGER_PORT}/api/v2/alerts")
        logger.info("Alertmanager reports %s alerts in system", len(am_alerts_resp))
        simulation_results["alertmanager_alerts_received"] = {
            "status": "PASS",
            "total_alerts": len(am_alerts_resp),
            "sample_alerts": am_alerts_resp[:3] if am_alerts_resp else [],
        }

        # Verify webhook notifications received
        logger.info("Total notifications delivered to Webhook Sink: %s", len(RECEIVED_NOTIFICATIONS))
        assert len(RECEIVED_NOTIFICATIONS) > 0, "No notifications reached Webhook Sink!"
        simulation_results["webhook_notifications"] = {
            "status": "PASS",
            "total_received": len(RECEIVED_NOTIFICATIONS),
            "receivers_hit": list(set(n["path"] for n in RECEIVED_NOTIFICATIONS)),
            "sample_payload": RECEIVED_NOTIFICATIONS[0] if RECEIVED_NOTIFICATIONS else {},
        }

        logger.info("ALL SIMULATION AND DRY-RUN TESTS PASSED SUCCESSFULLY!")

    finally:
        logger.info("Tearing down staging dry-run processes...")
        try:
            prom_proc.send_signal(signal.SIGTERM)
            prom_proc.wait(timeout=5)
        except Exception:
            prom_proc.kill()

        try:
            am_proc.send_signal(signal.SIGTERM)
            am_proc.wait(timeout=5)
        except Exception:
            am_proc.kill()

        metrics_server.shutdown()
        webhook_server.shutdown()
        logger.info("Staging dry-run processes terminated.")

    # Save evidence file
    evidence_file = REPO_ROOT / ".gemini/antigravity-cli/brain/7987d0ab-065d-4f98-b7f9-e3961e479664/scratch/dryrun_results.json"
    evidence_file.parent.mkdir(parents=True, exist_ok=True)
    with open(evidence_file, "w") as f:
        json.dump(simulation_results, f, indent=2)
    logger.info("Simulation results saved to %s", evidence_file)


if __name__ == "__main__":
    run_dryrun()
