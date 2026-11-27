"""FastAPI application entry point.

Runtime foundation:
  - Structlog structured logging
  - Request context middleware
  - Global error handlers
  - Health check endpoints
  - Startup validation
"""

from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from backend.api.router import api_router
from backend.api.routes.health import router as health_router
from backend.config import settings
from backend.core.error_handlers import register_error_handlers
from backend.core.logging import configure_logging, get_logger, reattach_logging_handler
from backend.core.middleware import RequestContextMiddleware
from backend.core.observability import DatabaseHealthCheck


def legacy_sla_checker_registration_enabled(
    *, legacy_checker_enabled: bool, sla_scan_enabled: bool
) -> bool:
    """P6c dual-scan guard for the DEPRECATED ``sla-overdue-checker`` registration.

    The legacy checker (``main.py`` B5 Phase 1 ``register_task``) is RETIRED:
    R5 root cause (p6-sla-audit.md §2) is that it was registered but never
    ``schedule_job()``'d, so it never fired — the P6b system SLA scan
    (``automation_schedules`` → S5 → S6 → ``SLAOverdueScanHandler``) is now the
    SINGLE breach-scan trigger. The registration survives ONLY as an explicit
    rollback path:

    - legacy flag ON  + scan flag OFF → True  (rollback: legacy checker registers)
    - legacy flag OFF + scan flag OFF → False (default after retirement — inert)
    - legacy flag OFF + scan flag ON  → False (new scan owns the cadence)
    - legacy flag ON  + scan flag ON  → False (guard: NEVER both scanners —
      the new scan is authoritative whenever its flag is on)

    No dual scanning at ANY flag combination.
    """
    return legacy_checker_enabled and not sla_scan_enabled



@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan — startup and shutdown."""

    # ── Startup ────────────────────────────────────────────────
    logger = get_logger("app")

    # Pre-declared so the GAP2a consumer metrics + the GAP4b Prometheus
    # exporter below can reference it safely when the event-publisher block
    # fails before the assignment (falls back to None → runtime metrics only).
    consumer_metrics = None

    # Re-attach structlog StreamHandler after uvicorn's logging init
    # (Stream D Phase 3: uvicorn may have displaced our handler)
    reattach_logging_handler()
    logger.info("application_starting", version=settings.APP_VERSION)

    # Verify database connectivity on startup
    db_check = DatabaseHealthCheck()
    db_result = await db_check.check()
    if db_result["status"] == "connected":
        logger.info("database_connected")
    else:
        logger.warning("database_unavailable", error=db_result.get("error"))

    # ── S3 storage fail-closed startup probe (S3-04, FD-06) ──────────
    # Runs ONLY when STORAGE_S3_WRITES_ENABLED is True. On failure it raises
    # and aborts application startup — there is NO fallback to local storage
    # (FD-05/FD-06). When writes are off (the default) this is a no-op and
    # startup is unaffected. Contradictory config (writes ON + backend != 's3')
    # also fails closed.
    try:
        from backend.infrastructure.storage.service import probe_storage

        await probe_storage(settings)
        if settings.STORAGE_S3_WRITES_ENABLED and settings.STORAGE_BACKEND == "s3":
            logger.info(
                "storage_probe_ok",
                backend=settings.STORAGE_BACKEND,
                bucket=settings.STORAGE_S3_BUCKET,
            )
    except RuntimeError as e:
        # Fail-closed: do NOT swallow. Re-raise to abort startup.
        logger.error("storage_startup_probe_failed", error=str(e))
        raise

    # Register domain event handlers (single point, P8 fix)
    from backend.core.event_registry import ensure_event_registry
    ensure_event_registry()
    logger.info("event_handlers_registered")

    # ── Start Event Publisher background task (Stream 3) ───────
    publisher = None
    try:
        from backend.infrastructure.event_publisher import EventPublisher
        from backend.infrastructure.canonical_outbox_repository import (
            CanonicalOutboxRepository,
        )
        from backend.infrastructure.consumers.graph_sync_consumer import GraphSyncConsumer
        from backend.infrastructure.consumers.deal_context_resolution_consumer import (
            DealContextResolutionConsumer,
        )
        from backend.database import async_session_factory

        publisher = EventPublisher(
            dsn=settings.DATABASE_SYNC_URL,
            poll_interval=1.0,
            batch_size=50,
            max_retries=3,
            backoff_base=1.0,
            repo=CanonicalOutboxRepository(session_factory=async_session_factory),
        )

        # Register GraphSync class-based consumer (with dedup via BaseConsumer)
        from backend.database import async_session_factory

        graph_sync = GraphSyncConsumer(
            dsn=settings.DATABASE_SYNC_URL,
            session_factory=async_session_factory,
        )

        # Register DealContextResolution consumer (with dedup via BaseConsumer)
        deal_context_resolution = DealContextResolutionConsumer(
            dsn=settings.DATABASE_SYNC_URL,
            session_factory=async_session_factory,
        )

        # Register KnowledgeRuntime consumer (with dedup via BaseConsumer)
        from backend.infrastructure.consumers.knowledge_runtime_consumer import (
            KnowledgeRuntimeConsumer,
        )

        knowledge_runtime = KnowledgeRuntimeConsumer(
            dsn=settings.DATABASE_SYNC_URL,
            session_factory=async_session_factory,
        )

        # Register DealAccounting consumer (with dedup via BaseConsumer)
        from backend.infrastructure.consumers.deal_accounting_consumer import (
            DealAccountingConsumer,
        )

        deal_accounting = DealAccountingConsumer(
            dsn=settings.DATABASE_SYNC_URL,
            session_factory=async_session_factory,
        )

        # Register DealTimeline consumer (B1 Phase 1.5 — deal.status_changed → deal_timeline_events)
        from backend.infrastructure.consumers.deal_timeline_consumer import (
            DealTimelineConsumer,
        )

        deal_timeline = DealTimelineConsumer(
            dsn=settings.DATABASE_SYNC_URL,
            session_factory=async_session_factory,
        )

        # Register B5 automation consumers
        from backend.infrastructure.consumers.sla_breach_consumer import (
            SLABreachConsumer,
        )
        from backend.infrastructure.consumers.sla_breach_adapter import (
            build_sla_breach_b5_adapter,
        )
        from backend.infrastructure.consumers.compliance_check_consumer import (
            ComplianceCheckConsumer,
        )
        from backend.infrastructure.consumers.compliance_check_adapter import (
            build_compliance_check_b5_adapter,
        )
        from backend.infrastructure.consumers.checkpoint_reminder_consumer import (
            CheckpointReminderConsumer,
        )
        from backend.infrastructure.consumers.checkpoint_reminder_adapter import (
            build_checkpoint_reminder_b5_adapter,
        )

        # ── B5 GAP2a: consumer runtime readiness (fail-closed policy) ──────
        # Settings → readiness model → immutable per-consumer policy → consumer
        # AND its builder (readiness.py — no env reads inside consumers).
        #   - routing flag OFF (default) → legacy path, unchanged;
        #   - flag ON + required execution chain → B5 path with the REAL
        #     execution/claiming/recovery/notification-requests flags (GAP-2
        #     fix: no more silent write-only durable work);
        #   - flag ON + missing chain + AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED
        #     → explicit queue-only observation stage (rollout C8.2 Шаг A);
        #   - flag ON + missing chain + queue-only OFF → BLOCKED: the consumer
        #     STAYS on the legacy path (S8 coexistence/rollback, GAP2a §8) —
        #     never silent write-only, never a silent drop; observable via
        #     metric + startup summary.
        from backend.services.automation.observability import AutomationMetrics
        from backend.services.automation.readiness import (
            AutomationRuntimeReadiness,
            ConsumerName,
        )

        consumer_metrics = AutomationMetrics()
        consumer_readiness = AutomationRuntimeReadiness.from_settings(settings)
        consumer_readiness.record_startup_metrics(consumer_metrics)

        sla_breach_policy = consumer_readiness.consumer_policy(ConsumerName.SLA_BREACH)
        compliance_check_policy = consumer_readiness.consumer_policy(
            ConsumerName.COMPLIANCE_CHECK
        )
        checkpoint_reminder_policy = consumer_readiness.consumer_policy(
            ConsumerName.CHECKPOINT_REMINDER
        )

        # S8a: sla_breach is flag-gated (single-active-path, M3) — flag ON +
        # full execution chain → B5 runtime path (idempotent ESCALATION task +
        # durable S6 attempt via the lazy builder, executed by the S6 runtime);
        # OFF or BLOCKED (GAP2a) → the legacy notification path (unchanged).
        # Rollback = disable the flag, no schema rollback.
        sla_breach = SLABreachConsumer(
            dsn=settings.DATABASE_SYNC_URL,
            session_factory=async_session_factory,
            b5_enabled=sla_breach_policy.effective_b5_enabled,
            b5_runtime_builder=lambda session: build_sla_breach_b5_adapter(
                session,
                system_user_id=UUID(settings.SYSTEM_USER_ID),
                execution_enabled=sla_breach_policy.execution_enabled,
                claiming_enabled=sla_breach_policy.claiming_enabled,
                recovery_enabled=sla_breach_policy.recovery_enabled,
                notification_requests_enabled=sla_breach_policy.notification_requests_enabled,
                metrics=consumer_metrics,
            ),
            runtime_status=sla_breach_policy.status,
        )

        # S8b: compliance_check is flag-gated (single-active-path, M3) — flag
        # ON → B5 runtime path (idempotent COMPLIANCE_REVIEW task via the lazy
        # builder — CREATE_TASK only, immediate path, no runtime deps); OFF
        # (default) → the legacy notification path (unchanged). Rollback =
        # disable the flag, no schema rollback.
        compliance_check = ComplianceCheckConsumer(
            dsn=settings.DATABASE_SYNC_URL,
            session_factory=async_session_factory,
            b5_enabled=compliance_check_policy.effective_b5_enabled,
            b5_runtime_builder=lambda session: build_compliance_check_b5_adapter(
                session,
                system_user_id=UUID(settings.SYSTEM_USER_ID),
                execution_enabled=compliance_check_policy.execution_enabled,
                claiming_enabled=compliance_check_policy.claiming_enabled,
                recovery_enabled=compliance_check_policy.recovery_enabled,
                notification_requests_enabled=compliance_check_policy.notification_requests_enabled,
                metrics=consumer_metrics,
            ),
            runtime_status=compliance_check_policy.status,
        )

        # S8c: checkpoint_reminder is flag-gated (single-active-path, M3) —
        # flag ON → B5 runtime path (idempotent STAGE_ENTRY reminder via the
        # lazy builder + per-deal recipient resolver); OFF (default) → the
        # legacy notification path (unchanged). Rollback = disable the flag,
        # no schema rollback.
        checkpoint_reminder = CheckpointReminderConsumer(
            dsn=settings.DATABASE_SYNC_URL,
            session_factory=async_session_factory,
            b5_enabled=checkpoint_reminder_policy.effective_b5_enabled,
            b5_runtime_builder=lambda session: build_checkpoint_reminder_b5_adapter(
                session,
                system_user_id=UUID(settings.SYSTEM_USER_ID),
                execution_enabled=checkpoint_reminder_policy.execution_enabled,
                claiming_enabled=checkpoint_reminder_policy.claiming_enabled,
                recovery_enabled=checkpoint_reminder_policy.recovery_enabled,
                notification_requests_enabled=checkpoint_reminder_policy.notification_requests_enabled,
                metrics=consumer_metrics,
            ),
            runtime_status=checkpoint_reminder_policy.status,
        )

        # GAP2a §7/§10 — central startup validation (non-fatal) + readiness
        # summary: per-consumer route / readiness / missing dependency codes.
        # %s positional args only (S6 regression guard) — no arbitrary logger
        # kwargs, no secrets, no org ids.
        readiness_logger = logging.getLogger("automation.consumer_readiness")
        for policy in (
            sla_breach_policy,
            compliance_check_policy,
            checkpoint_reminder_policy,
        ):
            status = policy.status
            readiness_logger.info(
                "automation_consumer_readiness consumer=%s routing=%s "
                "readiness=%s b5_effective=%s missing=%s codes=%s",
                status.consumer.value,
                status.routing_mode.value,
                status.runtime_readiness.value if status.runtime_readiness else "-",
                policy.effective_b5_enabled,
                ",".join(status.missing_dependencies) or "-",
                ",".join(status.missing_codes) or "-",
            )
        for warning in consumer_readiness.enablement_report().warnings:
            if warning.severity == "warning":
                readiness_logger.warning(
                    "automation_enablement_%s severity=%s classification=%s detail=%s",
                    warning.code,
                    warning.severity,
                    warning.classification,
                    warning.detail,
                )
            else:
                readiness_logger.info(
                    "automation_enablement_%s severity=%s classification=%s detail=%s",
                    warning.code,
                    warning.severity,
                    warning.classification,
                    warning.detail,
                )

        # Register EntityResolved consumer (Program C / ADR-052 — entity.resolved → SAME_AS edge)
        from backend.infrastructure.consumers.entity_resolved_consumer import (
            EntityResolvedConsumer,
        )

        entity_resolved = EntityResolvedConsumer(
            dsn=settings.DATABASE_SYNC_URL,
            session_factory=async_session_factory,
        )

        EVENT_TYPES = [
            "document.ready",
            "document.created",
            "document.deleted",
            "client.created",
            "client.updated",
            "client.deleted",
            "property.created",
            "property.updated",
            "property.deleted",
            "deal.created",
            "deal.updated",
            "deal.deleted",
            "deal.accounting_ready",
            "lead.converted",
            "lead.merged",
            # B5: previously unregistered events (dark events)
            "knowledge.revision",
            "sla.breached",
            "sla.warning",
            "compliance.check_passed",
            "compliance.check_failed",
            "checkpoint.completed",
        ]
        for et in EVENT_TYPES:
            publisher.register_consumer(et, graph_sync.consume)
        # Register DealContextResolution consumer specifically for document.ready
        publisher.register_consumer(
            "document.ready", deal_context_resolution.consume
        )
        # Register KnowledgeRuntime consumer specifically for document.ready
        publisher.register_consumer(
            "document.ready", knowledge_runtime.consume
        )
        # Register DealAccounting consumer specifically for deal.accounting_ready
        publisher.register_consumer(
            "deal.accounting_ready", deal_accounting.consume
        )
        # Register DealTimeline consumer specifically for deal.status_changed (B1 Phase 1.5)
        publisher.register_consumer(
            "deal.status_changed", deal_timeline.consume
        )
        # ── B5 Automation Consumer Registrations ──────────────────
        # SLABreachConsumer: sla.breached → escalation notification
        publisher.register_consumer(
            "sla.breached", sla_breach.consume
        )
        # ComplianceCheckConsumer: compliance.check_failed → notification
        publisher.register_consumer(
            "compliance.check_failed", compliance_check.consume
        )
        # ComplianceCheckConsumer: also listen for check_passed (logging only)
        publisher.register_consumer(
            "compliance.check_passed", compliance_check.consume
        )
        # CheckpointReminderConsumer: checkpoint.completed → next reminder
        publisher.register_consumer(
            "checkpoint.completed", checkpoint_reminder.consume
        )
        # EntityResolvedConsumer (ADR-052): entity.resolved → SAME_AS edge
        # (не добавляется в EVENT_TYPES — graph_sync не должен создавать узел
        #  для resolution-события; узлы обеспечивает сам consumer через sync_entity)
        publisher.register_consumer(
            "entity.resolved", entity_resolved.consume
        )

        app.state.event_publisher = publisher
        # R-D1 inertness gate: the outbox publisher drives ALL registered
        # consumers (including the legacy SLA-breach path that writes
        # `notifications`). When EVENT_PUBLISHER_ENABLED is False (default), the
        # background task is NOT created, so no event is consumed and no
        # consumer-driven DB write occurs. Manual API traffic is unaffected
        # (the publisher is out-of-band). The publisher object is still built
        # above (registration is inert without start()); it is never started.
        if settings.EVENT_PUBLISHER_ENABLED:
            app.state.publisher_task = asyncio.create_task(publisher.start())
            logger.info("event_publisher_started")
        else:
            app.state.publisher_task = None
            logger.info("event_publisher_disabled")
    except Exception as e:
        logger.warning("event_publisher_start_failed", error=str(e))
        app.state.event_publisher = None
        app.state.publisher_task = None

    # ── Activate APScheduler (B5 Phase 1) ───────────────────────
    try:
        from backend.core.scheduler import start_scheduler, register_task

        # P6c — legacy ``sla-overdue-checker`` RETIRED (deprecated, rollback
        # path only). R5 root cause: registered but never schedule_job()'d, so
        # it never fired; the P6b system SLA scan (automation_schedules → S5 →
        # S6 → SLAOverdueScanHandler) is now the SINGLE breach-scan trigger.
        # Registration happens ONLY when the explicit rollback flag is ON and
        # the new scan is OFF (dual-scan guard — never both scanners).
        if legacy_sla_checker_registration_enabled(
            legacy_checker_enabled=settings.AUTOMATION_LEGACY_SLA_CHECKER_ENABLED,
            sla_scan_enabled=settings.AUTOMATION_SLA_SCAN_ENABLED,
        ):
            # Register cron job: SLA overdue checker (every 15 min) — DEPRECATED
            async def sla_overdue_checker(job_id, payload):
                """Cron job: scan active SLAs and check for overdue/warning.

                Deprecated (P6c): rollback path only, behind
                AUTOMATION_LEGACY_SLA_CHECKER_ENABLED. The P6b system SLA scan
                is the canonical breach-scan trigger.
                """
                from backend.database import async_session_factory as asf
                from backend.services.sla_service import SLAService
                from backend.services.sla_repository import SLARepository
                from backend.services.playbook_repository import PlaybookRepository
                from backend.models.deal import Deal

                async with asf() as session:
                    # Fetch all active deals with non-completed SLAs
                    rows = await session.execute(
                        text(
                            """
                            SELECT DISTINCT d.id
                            FROM deals d
                            JOIN deal_slas ds ON ds.deal_id = d.id
                            WHERE ds.status NOT IN ('completed')
                              AND d.status NOT IN ('completed', 'cancelled', 'archived')
                            """
                        )
                    )
                    deal_ids = [row[0] for row in rows.fetchall()]
                    if not deal_ids:
                        logger.debug("sla_overdue_checker_no_active_slas")
                        return

                    sla_repo = SLARepository(session)
                    playbook_repo = PlaybookRepository(session)
                    sla_service = SLAService(session, playbook_repo, sla_repo)

                    for deal_id in deal_ids:
                        result = await session.get(Deal, deal_id)
                        if result is None:
                            continue
                        await sla_service.check_and_emit(result)

                logger.info(
                    "sla_overdue_checker_completed",
                    deals_checked=len(deal_ids),
                )

            register_task("sla-overdue-checker", sla_overdue_checker)
            logger.info("legacy_sla_checker_registered_deprecated_rollback_path")
        else:
            logger.info(
                "legacy_sla_checker_not_registered_deprecated_retired "
                "legacy=%s scan=%s",
                settings.AUTOMATION_LEGACY_SLA_CHECKER_ENABLED,
                settings.AUTOMATION_SLA_SCAN_ENABLED,
            )

        await start_scheduler()
        logger.info("apscheduler_started")
    except Exception as e:
        logger.warning("apscheduler_start_failed", error=str(e))

    # ── B5 GAP1a: production automation runtime composition ──────────
    # Constructs the S5c AutomationSchedulerRuntime + ND4
    # NotificationDeliveryRuntime with production dependencies, reusing the
    # composition factories (runtime_composition.py — no runtime internals
    # re-implemented here). Startup order: core DB deps → composition deps →
    # scheduler runtime start (if enabled) → delivery runtime start (if
    # enabled). Both runtimes are CONSTRUCTED but never START unless their
    # flags are on: acquire() with disabled flags is a documented no-op
    # (rollback = disable the flag, plan §15). Provider safety (GAP1a §4):
    # the NON-PRODUCTION StubNotificationProvider is never wired — the
    # delivery domain is forced into an explicitly disabled state whenever
    # the environment enables a delivery flag without a production provider.
    app.state.automation_runtime = None
    app.state.automation_runtime_session = None
    try:
        from backend.database import async_session_factory
        from backend.infrastructure.automation.runtime_composition import (
            ProductionAutomationConfig,
            build_production_automation_runtime,
        )

        automation_config = ProductionAutomationConfig.from_settings(settings)
        automation_session = async_session_factory()
        app.state.automation_runtime_session = automation_session
        automation_runtime = build_production_automation_runtime(
            automation_session, config=automation_config, settings=settings
        )
        app.state.automation_runtime = automation_runtime

        # P6b: idempotent SLA scan canonical-row bootstrap (dependency-matrix
        # gated — activates the row only when the full S5/S6 matrix is on).
        # Non-fatal: a transient DB failure must not block the runtime wiring.
        if automation_runtime.sla_scan is not None:
            try:
                bootstrap = await automation_runtime.sla_scan.bootstrap()
                logger.info(
                    "sla_scan_schedule_bootstrap",
                    created=bootstrap.created,
                    activated=bootstrap.activated,
                    deactivated=bootstrap.deactivated,
                    unchanged=bootstrap.unchanged,
                    blocked=bootstrap.blocked,
                    is_active=bootstrap.is_active,
                )
            except Exception as e:
                logger.warning("sla_scan_schedule_bootstrap_failed", error=str(e))

        # Scheduler runtime start — no-op when scheduler/election flags OFF.
        await automation_runtime.scheduler_runtime.acquire()
        scheduler_health = automation_runtime.scheduler_runtime.health_snapshot()
        logger.info(
            "automation_scheduler_runtime_configured",
            scheduler_enabled=scheduler_health.scheduler_enabled,
            leader_election_enabled=scheduler_health.leader_election_enabled,
            execution_dispatch_enabled=scheduler_health.execution_dispatch_enabled,
            recovery_dispatch_enabled=scheduler_health.recovery_dispatch_enabled,
            runtime_started=scheduler_health.runtime_started,
            worker_id=automation_runtime.scheduler_runtime.worker_id.value,
        )

        # Delivery runtime start — no-op when the scheduler/election flags are
        # OFF; provider-safety forced-disabled state is reflected in health.
        if automation_runtime.delivery_stack is not None:
            await automation_runtime.delivery_stack.runtime.acquire()
            delivery_runtime = automation_runtime.delivery_stack.runtime
            logger.info(
                "automation_delivery_runtime_configured",
                delivery_enabled=delivery_runtime.flags.delivery_enabled,
                claiming_enabled=delivery_runtime.flags.claiming_enabled,
                recovery_enabled=delivery_runtime.flags.recovery_enabled,
                matrix_ok=delivery_runtime.matrix.ok,
                gate_blocked=automation_runtime.delivery_gate_blocked,
                runtime_started=delivery_runtime.started,
                worker_id=delivery_runtime.worker_id.value,
            )
    except Exception as e:
        logger.warning("automation_runtime_wiring_failed", error=str(e))
        app.state.automation_runtime = None
        if app.state.automation_runtime_session is not None:
            try:
                await app.state.automation_runtime_session.close()
            except Exception:
                pass
            app.state.automation_runtime_session = None

    # ── B5 GAP4a: automation health aggregation (endpoint /health/automation) ──
    # ONE aggregator over the GAP-1 runtime + the GAP2a readiness model — never
    # a second runtime, never a second metrics stack. Wired even when the
    # runtime wiring failed (runtime=None → sections report disabled + a
    # sanitized error code; the endpoint still answers, GAP4a §6).
    app.state.automation_health = None
    try:
        # Defensive: ``consumer_readiness`` is built inside the event-publisher
        # try-block above; if that block failed early, fall back to a fresh
        # model from settings (pure flag computation, no env side effects).
        try:
            readiness_model = consumer_readiness
        except UnboundLocalError:
            from backend.services.automation.readiness import (
                AutomationRuntimeReadiness,
            )

            readiness_model = AutomationRuntimeReadiness.from_settings(settings)

        from backend.services.automation.health import AutomationHealthAggregator

        app.state.automation_health = AutomationHealthAggregator(
            runtime=app.state.automation_runtime,
            readiness=readiness_model,
        )
        logger.info("automation_health_aggregator_wired")
    except Exception as e:
        logger.warning("automation_health_wiring_failed", error=str(e))
        app.state.automation_health = None

    # ── B5 GAP4b: Prometheus export (canonical GET /metrics) ───────────
    # ONE exporter over the EXISTING in-memory AutomationMetrics instances
    # (the GAP-1 composition metrics + the GAP2a consumer metrics) — no
    # duplicate counters, no second metrics stack (GAP4b §2). Wired
    # defensively, exactly like the health aggregator: never raises into the
    # lifespan; an unwired exporter makes /metrics answer an empty (but
    # valid) exposition so a scrape target never 500s on boot races.
    app.state.automation_metrics_exporter = None
    try:
        metric_sources = []
        # ``consumer_metrics`` (GAP2a) is pre-declared above and set inside
        # the event-publisher try-block; it stays None when that block failed
        # early → the exporter falls back to the runtime metrics alone.
        if consumer_metrics is not None:
            metric_sources.append(consumer_metrics)
        runtime_metrics = getattr(
            getattr(app.state, "automation_runtime", None), "metrics", None
        )
        if runtime_metrics is not None:
            metric_sources.append(runtime_metrics)
        # P1 (S3-07C D7): the storage source exports the label-less
        # storage_* families on the live /metrics (all zeros while writes are
        # OFF — expected and diagnostic). Pure in-memory aggregator, always
        # available; appending it cannot raise.
        from backend.infrastructure.storage.metrics import storage_metrics

        metric_sources.append(storage_metrics)

        from backend.infrastructure.automation.metrics_export import (
            PrometheusAutomationExporter,
        )

        app.state.automation_metrics_exporter = PrometheusAutomationExporter(
            *metric_sources
        )
        logger.info(
            "automation_prometheus_exporter_wired sources=%s",
            len(metric_sources),
        )
    except Exception as e:
        logger.warning("automation_prometheus_wiring_failed", error=str(e))
        app.state.automation_metrics_exporter = None

    # ── Phase 3A: Prometheus Accounting Metrics Exporter ─────────────
    app.state.accounting_metrics_exporter = None
    try:
        from backend.accounting.metrics import (
            PrometheusAccountingExporter,
            accounting_metrics,
        )

        app.state.accounting_metrics_exporter = PrometheusAccountingExporter(
            accounting_metrics
        )
        logger.info("accounting_prometheus_exporter_wired")
    except Exception as e:
        logger.warning("accounting_prometheus_wiring_failed", error=str(e))
        app.state.accounting_metrics_exporter = None

    # ── Knowledge Runtime Bootstrap ────────────────────────────
    try:
        # The knowledge-runtime components live in the canonical
        # services/accounting_binding package, whose import layout is
        # `infrastructure.*` / `application.*` (no backend. prefix).  The
        # production PYTHONPATH (backend:repo-root) cannot resolve those
        # modules, so extend sys.path for this import block only.  The
        # accounting_binding root must come FIRST: it owns the canonical
        # `application` / `infrastructure` / `domain` packages used by the
        # integrator.  All backend.* imports are prefix-safe and unaffected.
        _ab_root = str(Path(__file__).resolve().parent.parent / "services" / "accounting_binding")
        _ab_inserted = _ab_root not in sys.path
        if _ab_inserted:
            sys.path.insert(0, _ab_root)

        try:
            from infrastructure.knowledge_persistence.postgresql_knowledge_revision_repository import (
                PostgreSQLKnowledgeRevisionRepository,
            )
            from infrastructure.knowledge_persistence.postgresql_projection_store import (
                PostgreSQLProjectionStore,
            )
            from application.knowledge_persistence.integrator import (
                KnowledgeRuntimeIntegrator,
            )
        finally:
            # accounting_binding ships top-level `application` / `infrastructure`
            # packages; it may lead sys.path only while its modules are imported,
            # otherwise it shadows first-party `backend.application.*` for the
            # rest of the process. Removal is unconditional (also on failure).
            while _ab_root in sys.path:
                sys.path.remove(_ab_root)

        dsn = settings.DATABASE_SYNC_URL
        # Both accounting_binding repositories take a psycopg2 DSN (sync
        # protocol expected by KnowledgeRuntimeIntegrator.integrate()).
        # Schema is migration-managed: the default flag is False so startup
        # never creates tables. Tables must already exist.
        revision_repository = PostgreSQLKnowledgeRevisionRepository(
            dsn=dsn,
            auto_create_table=settings.KNOWLEDGE_RUNTIME_AUTO_CREATE_TABLES,
        )
        projection_store = PostgreSQLProjectionStore(
            dsn=dsn,
            auto_create_table=settings.KNOWLEDGE_RUNTIME_AUTO_CREATE_TABLES,
        )
        app.state.integrator = KnowledgeRuntimeIntegrator(
            revision_repository=revision_repository,
            projection_store=projection_store,
        )
        logger.info(
            "knowledge_runtime_bootstrapped dsn=%s",
            dsn.replace(dsn[dsn.find(":")+1:dsn.rfind("@")], "***") if "@" in dsn else dsn,
        )
    except Exception as e:
        logger.warning("knowledge_runtime_bootstrap_failed", error=str(e))
        app.state.integrator = None

    # ── Accounting Worker Subsystem (Phase 2C) ─────────────────────
    app.state.accounting_supervisor = None
    if settings.ACCOUNTING_WORKERS_ENABLED:
        try:
            settings.validate_accounting_worker_config()
            from backend.accounting.orchestrator.db import get_worker_pool
            from backend.accounting.orchestrator.supervisor import WorkerSupervisor

            # Probe/warm up dedicated worker pool
            await get_worker_pool()
            supervisor = WorkerSupervisor(settings)
            app.state.accounting_supervisor = supervisor
            await supervisor.start()
            logger.info(
                "accounting_workers_started",
                instance=supervisor.instance_id,
                batch_size=settings.ACCOUNTING_WORKERS_BATCH_SIZE,
                poll_interval=settings.ACCOUNTING_WORKERS_POLL_INTERVAL_SEC,
                drain_enabled=settings.ACCOUNTING_WORKERS_DRAIN_ENABLED,
            )
        except Exception as e:
            logger.error("accounting_workers_start_failed", error=str(e))
            raise
    else:
        logger.info("accounting_workers_disabled")

    # Run startup health check
    try:
        from backend.scripts.validate_architecture import startup_health_check
        health = await startup_health_check()
        for msg in health:
            logger.info("health_check", check=msg)
    except Exception as e:
        logger.error("startup_health_check_failed", error=str(e))
        # Non-blocking: log but continue (DB may not be available at boot)

    yield  # ── Application running ──

    # ── Shutdown ───────────────────────────────────────────────
    logger.info("application_stopping")

    # ── Shutdown: Accounting Workers (Phase 2C) ────────────────────
    # Stop worker loops first, waiting for in-flight tasks up to bounded timeout
    supervisor = getattr(app.state, "accounting_supervisor", None)
    if supervisor is not None:
        try:
            await supervisor.stop(timeout=settings.ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC)
            logger.info("accounting_workers_stopped")
        except Exception as e:
            logger.warning("accounting_workers_stop_failed", error=str(e))
    else:
        # Guarantee worker connection pool cleanup if created
        from backend.accounting.orchestrator.db import release_worker_pool
        try:
            await release_worker_pool()
        except Exception:
            pass

    app.state.accounting_metrics_exporter = None

    # ── Shutdown: B5 automation runtimes (reverse of startup, idempotent) ──
    # Delivery first, then the scheduler (both share the leader election; the
    # scheduler release stops it). Tolerates never-started runtimes and
    # partial failures — each release is isolated.
    automation_runtime = getattr(app.state, "automation_runtime", None)
    if automation_runtime is not None:
        if automation_runtime.delivery_stack is not None:
            try:
                await automation_runtime.delivery_stack.runtime.release()
                logger.info("automation_delivery_runtime_stopped")
            except Exception as e:
                logger.warning("automation_delivery_runtime_stop_failed", error=str(e))
        try:
            await automation_runtime.scheduler_runtime.release()
            logger.info("automation_scheduler_runtime_stopped")
        except Exception as e:
            logger.warning("automation_scheduler_runtime_stop_failed", error=str(e))
    automation_session = getattr(app.state, "automation_runtime_session", None)
    if automation_session is not None:
        try:
            await automation_session.close()
            logger.info("automation_runtime_session_closed")
        except Exception as e:
            logger.warning("automation_runtime_session_close_failed", error=str(e))

    # Stop APScheduler (B5 Phase 1)
    try:
        from backend.core.scheduler import stop_scheduler
        await stop_scheduler()
        logger.info("apscheduler_stopped")
    except Exception as e:
        logger.warning("apscheduler_stop_failed", error=str(e))

    if hasattr(app.state, "publisher_task") and app.state.publisher_task:
        if hasattr(app.state, "event_publisher") and app.state.event_publisher:
            await app.state.event_publisher.stop()
        # Let the publisher drain in-flight events gracefully (5s timeout)
        try:
            await asyncio.wait_for(app.state.publisher_task, timeout=5.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            logger.warning("event_publisher_drain_timeout")
            app.state.publisher_task.cancel()
            try:
                await app.state.publisher_task
            except asyncio.CancelledError:
                pass
        logger.info("event_publisher_stopped")

    # Release pooled asyncpg connections. Without this, a process that starts
    # a second event loop (each TestClient, or a restarted worker) reuses
    # connections bound to the dead loop and fails with
    # "another operation is in progress".
    try:
        from backend.database import engine as db_engine

        await db_engine.dispose()
        logger.info("database_pool_disposed")
    except Exception as e:
        logger.warning("database_pool_dispose_failed", error=str(e))


def create_app() -> FastAPI:
    """Factory function to create and configure the FastAPI application."""
    # Configure structured logging first
    configure_logging()

    app = FastAPI(
        title=settings.APP_TITLE,
        version=settings.APP_VERSION,
        description=settings.APP_DESCRIPTION,
        lifespan=lifespan,
    )

    # ── Middleware (order matters: first added = outer) ─────────
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(RequestContextMiddleware)

    # ── Global error handlers ──────────────────────────────────
    register_error_handlers(app)

    # ── Routes ─────────────────────────────────────────────────
    app.include_router(api_router)
    app.include_router(health_router)

    return app


app = create_app()
