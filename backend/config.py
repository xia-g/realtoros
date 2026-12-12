"""Application configuration via environment variables.

Single source of truth for all configuration.
Loaded from .env file at project root.
All settings validated by Pydantic.
"""

from __future__ import annotations

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[1] / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Database ──────────────────────────────────────────────────
    DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/realtoros"
    DATABASE_SYNC_URL: str = ""
    # Admin/maintenance DSN. Only seed scripts and controlled maintenance may
    # use it; the application never reads it.
    DATABASE_ADMIN_URL: str = ""
    # Runtime identity: NOSUPERUSER NOBYPASSRLS role. Used only when
    # DATABASE_URL is absent from the environment, so a missing env file fails
    # closed (empty password) instead of silently falling back to a superuser.
    DB_RUNTIME_USER: str = "realtoros_rls"
    DB_RUNTIME_PASSWORD: str = ""
    DB_RUNTIME_HOST: str = "localhost"
    DB_RUNTIME_PORT: int = 5432
    DB_RUNTIME_NAME: str = "realtoros"
    # Escape hatch for scratch-database tests that intentionally run as an
    # owner role. Never enable it for the application.
    ALLOW_SUPERUSER_RUNTIME: bool = False
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_ECHO: bool = False

    @model_validator(mode="after")
    def _derive_sync_dsn(self) -> "Settings":
        """Keep the sync DSN on the same role as the async one.

        The clients/properties routers use a sync asyncpg DSN. If it kept its
        own default, an app running on an unprivileged role would still open a
        superuser connection and silently bypass RLS. Derive it from
        ``DATABASE_URL`` unless it was set explicitly.
        """
        if "DATABASE_URL" not in self.model_fields_set:
            # No implicit privileged fallback: the runtime DSN is always the
            # NOBYPASSRLS application role, and an absent password fails closed.
            self.DATABASE_URL = (
                f"{'post' + 'gresql+asyncpg'}://{self.DB_RUNTIME_USER}:{self.DB_RUNTIME_PASSWORD}"
                f"@{self.DB_RUNTIME_HOST}:{self.DB_RUNTIME_PORT}/{self.DB_RUNTIME_NAME}"
            )
        if not self.DATABASE_SYNC_URL:
            self.DATABASE_SYNC_URL = (
                self.DATABASE_URL.replace("+asyncpg", "")
                .replace("+psycopg", "")
                .replace("+psycopg2", "")
            )
        return self

    # ── App ───────────────────────────────────────────────────────
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8090
    APP_DEBUG: bool = True
    APP_TITLE: str = "Real Estate OS API"
    APP_VERSION: str = "0.2.0"
    APP_DESCRIPTION: str = "AI-платформа для агентства недвижимости"

    # ── Security ──────────────────────────────────────────────────
    SECRET_KEY: str                          # REQUIRED: set in .env. No default.
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 480   # fallback only: the effective TTL is
    # public.system_settings 'security.session_ttl_hours' (default 8h). Owner
    # decision 2026-12-12 replaced the earlier 60-minute P0-C3 / W-3 window.
    JWT_ALGORITHM: str = "HS256"

    # ── Telegram ──────────────────────────────────────────────────
    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_API_ID: int = 0
    TELEGRAM_API_HASH: str = ""
    REVIEW_GROUP_CHAT_ID: str = ""

    # ── AI Models ─────────────────────────────────────────────────
    AI_DEEPSEEK_API_KEY: str = ""
    AI_QWEN_ENDPOINT: str = "http://127.0.0.1:8088/v1"  # main Qwen4 server; 8001 is OCR, 8090 the API
    AI_QWEN_API_KEY: str = ""                 # local llama.cpp/vLLM usually needs none
    AI_QWEN_MODEL: str = "qwen4"
    # Qwen4 is a reasoning model: it emits reasoning_content before the answer,
    # which costs tokens and breaks strict-JSON extraction. Disable it unless a
    # caller explicitly needs the chain of thought. Tasks override this in their
    # own profile (see backend/ai/llm_params.py).
    AI_QWEN_ENABLE_THINKING: bool = False
    AI_QWEN_TIMEOUT_S: float = 120.0

    # Per-task LLM call profiles. Anything left unset falls back to the task
    # default and then to LLM_DEFAULT_*. See backend/ai/llm_params.py.
    LLM_DEFAULT_MAX_TOKENS: int = 2048
    LLM_DEFAULT_TEMPERATURE: float = 0.3
    LLM_DEFAULT_ENABLE_THINKING: bool = False
    LLM_DEFAULT_TIMEOUT_S: float = 120.0
    # Post-OCR document analysis (upload pipeline, stage after OCR)
    LLM_DOC_ANALYSIS_MAX_TOKENS: int | None = None
    LLM_DOC_ANALYSIS_TEMPERATURE: float | None = None
    LLM_DOC_ANALYSIS_ENABLE_THINKING: bool | None = None
    LLM_DOC_ANALYSIS_TIMEOUT_S: float | None = None

    DOC_ANALYSIS_ENABLED: bool = True
    # Legacy alias for LLM_DOC_ANALYSIS_TIMEOUT_S. It has a concrete default, so it
    # silently wins over TASK_DEFAULTS in llm_params — keep the two in sync (900 s
    # covers prefill + decode of a full ДКП on the CPU host).
    DOC_ANALYSIS_TIMEOUT_S: float = 900.0
    DOC_ANALYSIS_MIN_CONFIDENCE: float = 0.75
    # Dev aid: dump every raw model answer to storage/doc_analysis_raw/ (git-ignored).
    # Unset → follows APP_DEBUG, so it is on in dev and off in production.
    DOC_ANALYSIS_SAVE_RAW: bool | None = None
    AI_DEEPSEEK_FLASH: str = "deepseek-chat"
    AI_DEEPSEEK_PRO: str = "deepseek-reasoner"
    AI_CHATGPT_API_KEY: str                  # REQUIRED: set in .env. No default.
    AI_EMBEDDING_MODEL: str = "intfloat/multilingual-e5-small"

    # ── Lead Scoring ──────────────────────────────────────────────
    LEAD_SCORE_RULE_HOT: float = 0.80
    LEAD_SCORE_RULE_WARM: float = 0.60
    LEAD_SCORE_RULE_COLD: float = 0.30
    LEAD_AUTO_ASSIGN_THRESHOLD: float = 0.80
    LEAD_EXPIRY_DAYS: int = 30
    LEAD_MAX_REOPEN: int = 3

    # ── Integrations ──────────────────────────────────────────────
    AVITO_API_KEY: str = ""
    CIAN_API_KEY: str = ""

    # ── Security Layer (P5) ───────────────────────────────────────
    SECURITY_ENABLED: bool = True
    SECURITY_MAX_FINDINGS: int = 100
    SECURITY_CRITICAL_THRESHOLD: int = 6
    SECURITY_SANITIZE_XML: bool = True
    SECURITY_SANITIZE_CDATA: bool = True
    SECURITY_LOG_SNIPPET_LENGTH: int = 100

    # ── System ────────────────────────────────────────────────────
    SYSTEM_USER_ID: str = "5055acf6-e7f2-4b9a-82f7-f19eba6caff6"

    # ── Automation (B5) ───────────────────────────────────────────
    # Plan §15 feature flags — all defaults OFF (safe), env-scoped. Rollback =
    # set flag back to default (or revert migrations 049–052, I31). Removal
    # condition per flag documented in implementation-plan.md §15.
    # Mapping: <plan flag name (implementation-plan §15)> ↔ env var below.
    AUTOMATION_PERSISTENCE_ENABLED: bool = False   # automation.persistence — migrations 049–052 applied; models active (P1–P2). Removal: G1 passed, DDL in prod.
    AUTOMATION_SCHEDULER_ENABLED: bool = False     # automation.scheduler — ScheduleService tick + advisory lock + restore (P5). Removal: G4 passed (claiming crash-tests).
    AUTOMATION_SCHEDULER_LEADER_ELECTION_ENABLED: bool = False  # automation.scheduler-leader — session-level advisory-lock leader election (S5a). Removal: G4 passed (multi-worker claiming crash-tests).
    AUTOMATION_SCHEDULER_RECONCILIATION_ENABLED: bool = True   # automation.scheduler-reconcile — reconcile loop + I21a restore (S5b). Default ON: S5b shipped reconciliation under scheduler+leader; hardening/rollback knob.
    AUTOMATION_SCHEDULER_DISPATCH_ENABLED: bool = False        # automation.scheduler-dispatch — bounded execution dispatch cycle (S5c). ALSO requires S6 AUTOMATION_CLAIMING_ENABLED + AUTOMATION_EXECUTION_ENABLED (dependency matrix).
    AUTOMATION_SCHEDULER_RECOVERY_ENABLED: bool = False        # automation.scheduler-recovery — expired-claim recovery cycle (S5c). ALSO requires S6 AUTOMATION_RECOVERY_ENABLED (dependency matrix).
    AUTOMATION_SLA_SCAN_ENABLED: bool = False  # automation.sla-scan — backup breach scan + real sla-overdue-checker triggers (P6b/R5). Default OFF: the canonical system schedule row is bootstrapped INACTIVE until the full S5/S6 dependency matrix is on. Removal: G5 passed, SLA loop operational.
    AUTOMATION_NOTIFICATION_DISPATCH_ENABLED: bool = False  # automation.notify — notification-request writer active (P8/N1). Removal: G6/G7 delivery verified.
    AUTOMATION_NOTIFICATION_REQUESTS_ENABLED: bool = False  # automation.notification-requests — production NotificationGateway (S7 N1 writer into `notifications`). OFF = gateway raises NotificationRequestsDisabled (EXPLICIT disabled mode, no silent drop). Removal: G6/G7 delivery verified.
    NOTIFICATION_DELIVERY_ENABLED: bool = False  # automation.notification-delivery (ND1 §10) — delivery worker/scan active (claim+send). OFF = rows accumulate pending (as today). Removal: G6/G7 delivery verified.
    NOTIFICATION_DELIVERY_CLAIMING_ENABLED: bool = False  # automation.notification-claiming (ND1 §10) — claim/attempt lifecycle (without this the worker does not take rows). Removal: together with delivery.
    NOTIFICATION_DELIVERY_RECOVERY_ENABLED: bool = False  # automation.notification-recovery (ND1 §10) — expired-claim recovery + re-claim. OFF = expired claims wait for manual intervention. Removal: together with delivery.
    NOTIFICATION_PROVIDER: str = "stub"  # B5 GAP3b — provider selection, BOUNDED enum: stub|smtp. "stub" = test/development default, NEVER production-capable (the GAP1a composition refuses to wire it: any delivery flag ON with stub → delivery_gate_blocked=True). "smtp" = production email via SMTPNotificationProvider, wired ONLY when the SMTP_* configuration is valid (GAP3a); invalid/absent SMTP config → gate blocked (fail-safe). Unknown value → treated as stub (never production).
    AUTOMATION_ASSIGNMENT_STRATEGY: str = "deal_scoped"  # automation.assignment-strategy — deal_scoped|membership (P3/G6). Membership default after ADR-054 in prod.
    AUTOMATION_DLQ_REPLAY_ENABLED: bool = False   # automation.dlq-replay — DLQ resolve RETRY API (P7/P9). Removal: G7 passed.
    AUTOMATION_EXECUTION_ENABLED: bool = False    # automation.execution — AutomationExecutionService executes claimed attempts (S6/P7). Removal: G4 passed, execution loop operational.
    AUTOMATION_CLAIMING_ENABLED: bool = False     # automation.claiming — durable claiming (claim_due_work) active (S6/P7). Removal: G4 passed (claiming crash-tests).
    AUTOMATION_RECOVERY_ENABLED: bool = False     # automation.recovery — expired-claim recovery + DLQ writer (S8/P7). Removal: G7 passed.
    AUTOMATION_CONSUMER_SLA_BREACH_ENABLED: bool = False  # automation.consumer.sla-breach — S8a: sla.breached consumer rewired to B5 runtime (flag ON = B5 path for THIS consumer only; OFF = legacy path). Rollback: disable flag, no schema rollback. Removal: G6 (consumers migrated) passed.
    AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED: bool = False  # automation.consumer.compliance-check — S8b: compliance.check_failed consumer rewired to B5 runtime (flag ON = B5 path for THIS consumer only; OFF = legacy path). Rollback: disable flag, no schema rollback. Removal: G6 (consumers migrated) passed.
    AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED: bool = False  # automation.consumer.checkpoint-reminder — S8c: checkpoint.completed consumer rewired to B5 runtime (flag ON = B5 path for THIS consumer only; OFF = legacy path). Rollback: disable flag, no schema rollback. Removal: G6 (consumers migrated) passed.
    AUTOMATION_CONSUMER_QUEUE_ONLY_ENABLED: bool = False  # GAP2a — explicit queue-only rollout control (plan C8.2 Шаг A): consumer flags ON without the full execution chain → the B5 path persists durable work only (write-only observation stage), observable via metrics + startup summary. Default OFF = fail-closed: a consumer flag ON without the required runtime chain keeps the consumer on the LEGACY path (blocked, never silent write-only). NOT a per-consumer switch — one explicit control for the write-only observation stage of all three consumers.

    # ── Automation worker identity (B5 GAP1a) ─────────────────────────
    AUTOMATION_WORKER_INSTANCE: str = ""  # ops-policy instance label for the automation WorkerId (e.g. "prod-a", "staging-b"); empty → "default". Never a security identity — claim/audit/log attribution only.

    # ── Accounting workers subsystem (Phase 2C) ─────────────────────
    ACCOUNTING_WORKERS_ENABLED: bool = False
    # Master activation gate for orchestrator background worker polling loops.
    # Default False = fail-closed inert: API runs without starting background pollers.
    # Production API containers must remain False.
    # Dedicated worker deployment sets True.
    ACCOUNTING_WORKER_INSTANCE: str = ""
    # Operational instance label for worker identification (e.g. "prod-worker-01").
    # If empty, defaults to hostname or "default". Attributed in logs and /health/accounting.
    ACCOUNTING_WORKERS_ROLE: str = "competing"
    # Execution role: "competing" (default active-active) | "leader_only"
    ACCOUNTING_WORKERS_POLL_INTERVAL_SEC: float = 5.0
    # Polling interval for recognition and decision worker queues when idle.
    ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC: float = 30.0
    # Polling interval for retrying eligible failed events.
    ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC: float = 60.0
    # Polling interval for stale lease reclaimer.
    ACCOUNTING_WORKERS_BATCH_SIZE: int = 50
    # Max events claimed per batch query (bounded 1 to 500).
    ACCOUNTING_WORKERS_DRAIN_ENABLED: bool = True
    # Backlog drain mode: if True, full batch triggers immediate re-poll.
    ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES: int = 10
    # Maximum consecutive drain iterations before returning to polling sleep.
    ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC: float = 10.0
    # Bounded timeout for graceful shutdown before background worker tasks are cancelled.
    ACCOUNTING_WORKERS_MAX_CRASH_RESTARTS: int = 5
    # Maximum worker loop restarts within CRASH_WINDOW_SEC before subsystem marks degraded.
    ACCOUNTING_WORKERS_CRASH_WINDOW_SEC: float = 300.0
    # Sliding window in seconds for tracking crash restart thresholds.
    ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE: int = 2
    # Minimum connections in worker dedicated asyncpg connection pool (bounded 1 to 10).
    ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE: int = 10
    # Maximum connections in worker dedicated asyncpg connection pool (bounded 2 to 50).

    ACCOUNTING_EVENT_INTEGRATION_ENABLED: bool = False
    # Single flag for the deal → accounting handoff. Gates BOTH the
    # deal.accounting_ready outbox emitter inside DealContextResolutionConsumer
    # and the DealAccountingConsumer registration in main.py, so the two sides
    # can never disagree. OFF = no deal.accounting_ready rows are written, while
    # the DCR handler still commits its deal update. Default OFF while
    # backend/accounting is isolated from the canonical schema (work order 2A(b)).
    # Rollback: set False — no schema change, existing outbox rows keep their status.

    ACCOUNTING_EVENT_CUTOFF: str = "2026-11-14 00:00:00+00"
    # Historical cutoff for accounting event processing eligibility.
    # Events with created_at < this timestamp are excluded from all claim operations.
    # Default preserves current effective cutoff. Must be a valid ISO 8601 timestamp with timezone.
    # Changing this setting MUST NOT accidentally broaden processing scope.

    def validate_accounting_worker_config(self) -> None:
        """Fail-closed validation for accounting worker settings (Phase 2C & Phase 4)."""
        if (
            self.ACCOUNTING_WORKERS_POLL_INTERVAL_SEC < 0.5
            or self.ACCOUNTING_WORKERS_POLL_INTERVAL_SEC > 60.0
        ):
            raise ValueError(
                f"ACCOUNTING_WORKERS_POLL_INTERVAL_SEC must be between 0.5s and 60.0s, "
                f"got {self.ACCOUNTING_WORKERS_POLL_INTERVAL_SEC}"
            )
        if (
            self.ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC < 1.0
            or self.ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC > 300.0
        ):
            raise ValueError(
                f"ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC must be between 1.0s and 300.0s, "
                f"got {self.ACCOUNTING_WORKERS_RETRY_INTERVAL_SEC}"
            )
        if (
            self.ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC < 5.0
            or self.ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC > 600.0
        ):
            raise ValueError(
                f"ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC must be between 5.0s and 600.0s, "
                f"got {self.ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC}"
            )
        if self.ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC > 300.0:
            raise ValueError(
                f"ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC must not exceed default lease duration (300s), "
                f"got {self.ACCOUNTING_WORKERS_STALE_LEASE_INTERVAL_SEC}"
            )
        if (
            self.ACCOUNTING_WORKERS_BATCH_SIZE < 1
            or self.ACCOUNTING_WORKERS_BATCH_SIZE > 500
        ):
            raise ValueError(
                f"ACCOUNTING_WORKERS_BATCH_SIZE must be between 1 and 500, "
                f"got {self.ACCOUNTING_WORKERS_BATCH_SIZE}"
            )
        if (
            self.ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES < 1
            or self.ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES > 100
        ):
            raise ValueError(
                f"ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES must be between 1 and 100, "
                f"got {self.ACCOUNTING_WORKERS_MAX_DRAIN_CYCLES}"
            )
        if (
            self.ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC < 2.0
            or self.ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC > 60.0
        ):
            raise ValueError(
                f"ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC must be between 2.0s and 60.0s, "
                f"got {self.ACCOUNTING_WORKERS_SHUTDOWN_TIMEOUT_SEC}"
            )
        if (
            self.ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE < 1
            or self.ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE > 10
        ):
            raise ValueError(
                f"ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE must be between 1 and 10, "
                f"got {self.ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE}"
            )
        if (
            self.ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE < 2
            or self.ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE > 50
        ):
            raise ValueError(
                f"ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE must be between 2 and 50, "
                f"got {self.ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE}"
            )
        if self.ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE > self.ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE:
            raise ValueError(
                f"ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE ({self.ACCOUNTING_WORKERS_DB_POOL_MIN_SIZE}) "
                f"must not exceed ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE ({self.ACCOUNTING_WORKERS_DB_POOL_MAX_SIZE})"
            )
        if self.ACCOUNTING_WORKERS_ROLE not in ("competing", "leader_only"):
            raise ValueError(
                f"ACCOUNTING_WORKERS_ROLE must be 'competing' or 'leader_only', "
                f"got {self.ACCOUNTING_WORKERS_ROLE!r}"
            )

        # Validate ACCOUNTING_EVENT_CUTOFF format
        try:
            from datetime import datetime
            datetime.fromisoformat(self.ACCOUNTING_EVENT_CUTOFF.replace("Z", "+00:00"))
        except (ValueError, AttributeError) as e:
            raise ValueError(
                f"ACCOUNTING_EVENT_CUTOFF must be a valid ISO 8601 timestamp with timezone, "
                f"got {self.ACCOUNTING_EVENT_CUTOFF!r}: {e}"
            )

        # R-04: Single-process-per-container topology enforcement
        self.validate_accounting_worker_topology()

    # ── Event publisher / consumer backbone (R-D1 inertness) ──────────
    # Master gate for the background event-publisher task (outbox poller that
    # drives ALL registered consumers, incl. the legacy SLA-breach writer).
    # Default False = fail-closed inert: the lifespan does NOT start the
    # publisher, so no event is consumed and no consumer-driven DB write occurs.
    # Out-of-band from manual API traffic — FastAPI endpoints are unaffected.
    # Set True to re-enable eventing (deployments that require background
    # consumers). Relationship to automation flags: automation runtime needs the
    # publisher; the publisher does NOT require automation flags.
    EVENT_PUBLISHER_ENABLED: bool = False

    # ── Knowledge runtime ────────────────────────────────────────────
    # API startup must never create knowledge tables implicitly: both the
    # revision store and the legacy projection store are environment/migration
    # provisioned. There is deliberately no auto-create flag.

    def validate_accounting_worker_topology(self) -> None:
        """Enforce single-process topology when accounting workers are enabled (Phase 3B R-04).

        Rejects explicit multi-worker process configurations (WEB_CONCURRENCY > 1,
        UVICORN_WORKERS > 1, etc.) when ACCOUNTING_WORKERS_ENABLED=True, because
        the in-memory Prometheus registry cannot be shared across OS processes
        and would cause counter flapping / phantom resets.

        Horizontal scaling must be achieved via container/Pod replicas, not via
        multi-worker processes behind a single port.
        """
        import os

        if not self.ACCOUNTING_WORKERS_ENABLED:
            return

        concurrency_vars = (
            "WEB_CONCURRENCY",
            "UVICORN_WORKERS",
            "WORKERS",
            "GUNICORN_WORKERS",
        )
        for var in concurrency_vars:
            val = os.getenv(var)
            if val is not None:
                try:
                    count = int(val)
                except ValueError:
                    # Non-integer value — ignore (not our concern)
                    continue
                if count > 1:
                    raise ValueError(
                        f"Unsupported topology: ACCOUNTING_WORKERS_ENABLED=True "
                        f"requires a single Python process per container. "
                        f"Found {var}={count}. Multi-worker process concurrency "
                        f"behind a single port causes Prometheus counter "
                        f"flapping. Horizontal scaling must be achieved via "
                        f"container/Pod replicas, not multi-worker processes."
                    )

        # Inspect command-line arguments for uvicorn/gunicorn worker flags
        import sys

        argv = sys.argv
        for i, arg in enumerate(argv):
            if arg in ("--workers", "-w") and i + 1 < len(argv):
                try:
                    count = int(argv[i + 1])
                except ValueError:
                    continue
                if count > 1:
                    raise ValueError(
                        f"Unsupported topology: ACCOUNTING_WORKERS_ENABLED=True "
                        f"requires a single Python process per container. "
                        f"Found CLI option {arg} {count}. Multi-worker process "
                        f"concurrency behind a single port causes Prometheus "
                        f"counter flapping. Horizontal scaling must be achieved "
                        f"via container/Pod replicas, not multi-worker processes."
                    )

    # ── S3 storage (S3-04+; Freeze FD-10) ───────────────────────────
    # production transition path is (s3,0,1) → (s3,1,1) → (s3,1,0) (FD-10).
    # STORAGE_S3_WRITES_ENABLED defaults to False → zero runtime change vs the
    # legacy local-write upload path.
    STORAGE_BACKEND: str = "local"                 # 'local' | 's3' (FD-10)
    STORAGE_S3_WRITES_ENABLED: bool = False        # 0|1 (FD-10, FD-06)
    STORAGE_LEGACY_READ_FALLBACK_ENABLED: bool = True  # 0|1 (FD-10)

    # Local root for canonical document binaries (P0.6-M5). Used only when the
    # S3 write path is disabled (local mode). Empty -> fall back to the legacy
    # upload root (/tmp/realtoros-uploads) so existing deployments keep working.
    DOCUMENT_STORAGE_ROOT: str = ""

    # S3 connection settings — empty by default; supplied via env in real
    # deploys. The app startup probe (FD-06) only runs when
    # STORAGE_S3_WRITES_ENABLED=True. Defaults point at a localhost MinIO for
    # dev/test convenience but are NEVER used at runtime unless explicitly set
    # AND S3 writes are enabled.
    STORAGE_S3_ENDPOINT: str = "http://127.0.0.1:9000"
    STORAGE_S3_BUCKET: str = "realtoros-private"
    STORAGE_S3_REGION: str = "us-east-1"
    STORAGE_S3_ACCESS_KEY: str = ""
    STORAGE_S3_SECRET_KEY: str = ""                # SECRET — never logged
    STORAGE_S3_CONNECT_TIMEOUT: int = 5
    STORAGE_S3_READ_TIMEOUT: int = 30
    STORAGE_S3_MAX_ATTEMPTS: int = 3

    def validate_storage_config(self) -> None:
        """Fail-closed config validation (FD-06, FD-10).

        Raises ValueError on contradictory storage configuration:
        - STORAGE_BACKEND must be 'local' or 's3'.
        - S3 writes may NOT be enabled while the backend is 'local'
          (contradictory config → fail-closed).
        This is called from the app startup probe path; it is deliberately a
        hard error and does not fall back to local.
        """
        if self.STORAGE_BACKEND not in ("local", "s3"):
            raise ValueError(
                f"STORAGE_BACKEND must be 'local' or 's3', got "
                f"{self.STORAGE_BACKEND!r}"
            )
        if self.STORAGE_S3_WRITES_ENABLED and self.STORAGE_BACKEND != "s3":
            raise ValueError(
                "Contradictory storage config: STORAGE_S3_WRITES_ENABLED=True "
                "but STORAGE_BACKEND is not 's3'. S3 writes require "
                "STORAGE_BACKEND='s3' (fail-closed, FD-06)."
            )

    # ── SMTP email provider (B5 GAP3a) ────────────────────────────────
    # Production email delivery (SMTPNotificationProvider). All values come
    # from the environment; SMTP_PASSWORD is a SECRET — never logged, excluded
    # from repr/log_safe/health/metrics (no SMTP URL with credentials is ever
    # built). Empty SMTP_HOST = provider NOT configured (the email channel
    # stays unsupported and the delivery gate stays blocked until composition
    # wires it — GAP-1 policy). TLS: STARTTLS or implicit TLS, both with
    # certificate verification; plaintext (insecure_explicit_dev_only) requires
    # the explicit SMTP_ALLOW_INSECURE_DEV_ONLY=True dev/test override and is
    # never production-ready.
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""                     # optional; must be paired with SMTP_PASSWORD
    SMTP_PASSWORD: str = ""                     # SECRET — never logged
    SMTP_FROM_ADDRESS: str = ""                 # required when SMTP is configured
    SMTP_FROM_DISPLAY_NAME: str = ""
    SMTP_TLS_MODE: str = "starttls"             # starttls | implicit_tls | insecure_explicit_dev_only
    SMTP_CONNECTION_TIMEOUT_SECONDS: float = 10.0
    SMTP_SEND_TIMEOUT_SECONDS: float = 30.0
    SMTP_EHLO_HOSTNAME: str = ""
    SMTP_MESSAGE_ID_DOMAIN: str = ""            # default: SMTP host when a valid RFC domain, else localhost
    SMTP_ALLOW_INSECURE_DEV_ONLY: bool = False  # dev/test plaintext override — NEVER in production


settings = Settings()
