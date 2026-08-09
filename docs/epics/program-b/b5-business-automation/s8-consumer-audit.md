# S8 — Consumer Pre-flight Audit + sla_breach migration (S8a)

> Slice: **S8a** (1/4) — audit all 3 B5 consumers, migrate **sla_breach** only.
> Branch: `feature/b5-business-automation` · HEAD `a8847d8` (S7 closed, DB head 056, 721 automation unit tests).
> Scope guards: compliance_check/checkpoint_reminder migration = S8b/S8c (NOT here). R5 (sla-overdue-checker registered but NOT `schedule_job()`'d) is NOT closed by consumer migration (P6). No migration 057, no legacy deletion, no global all-consumers flag.

---

## 1. M3 coexistence semantics (freeze §15 ↔ S8 refinement)

**Freeze §15 M3** (original wording): "coexistence: consumer'ы продолжают писать notifications И создают automation-объекты (аддитивные write paths)… job_key UNIQUE защищает от дублей; reconciliation не требуется (M3 — coexistence, дублей нет)" — i.e. the phase where legacy consumers and the new automation objects live side by side in the codebase.

**S8 refinement (this slice, per B5.4/G6 plan §14.3):** coexistence is *flag-gated, single-active-path*, NOT dual-write:

- each consumer gets its own feature flag (`automation.consumer.sla-breach`, env `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED`, default **False**);
- legacy path stays the active production path while the flag is OFF (zero behavior change);
- flag ON switches **only this consumer** to the B5 runtime path;
- **exactly one path is active per production event** — never both (no dual side effects for one event);
- test mode may exercise both paths on isolated fixtures (flag toggled per test);
- rollback = disable the flag → the prior path resumes; **no schema rollback** (all B5 tables already exist from M1/M2, 049–052/056);
- duplicate protection is layered: BaseConsumer dedup (`consumer_processed_events`, E12 non-atomic) + deterministic job_key (ID1/ID2: `UNIQUE(job_key, attempt)`) + S4/N4 notification dedup_key.

M3 in the current code therefore means: **both code paths coexist in the tree; production runs exactly one; the B5 objects (automation_tasks, automation_job_executions, automation_escalations, notifications.organization_id) are additive and never double-written per event.**

---

## 2. Consumer audit — sla_breach

| Aspect | Finding |
|---|---|
| Source module | `backend/infrastructure/consumers/sla_breach_consumer.py` — `SLABreachConsumer(BaseConsumer)` |
| Registered event types | `sla.breached` (main.py:194) |
| Producers | `SLAService._emit_sla_breached` → `_emit_sla_event` (sla_service.py:316, 243–261) |
| Payload schema (v1) | `deal_id: str`, `sla_id: str`, `stage_key: str`, `due_date: str(ISO date)`, `status: "breached"`, `progress: float`, `organization_id: str\|null` |
| Org availability | payload `organization_id` present (nullable, from `deal.organization_id`, sla_service.py:258) — **no producer change needed** |
| Deal/doc/workflow identity | `deal_id` (aggregate `Deal`); no doc/workflow refs |
| Retry/idempotency | BaseConsumer: check→process→mark on `consumer_processed_events` (non-atomic, E12); no job_key at consumer level |
| Side effects | 1 × `notifications` row (`notification_type="sla_breach"`, `status="pending"`, payload carries org/escalation_level=1/source_event_id) |
| Hardcoded recipient | **YES** — `user_id=UUID("5055acf6-…")` SYSTEM_USER_ID (config.py:77); E5/G2/G3 |
| Direct table writes | YES — `session.add(Notification)` in `_process` (no service layer) |
| Transaction ownership | consumer's own `async with self._session_factory()` + `commit()` |
| Audit/event emission | none (structlog only: `sla_breach_escalation` / `sla_breach_notification_created`) |
| Failure handling | BaseConsumer — exception → `ConsumerResult(retryable=True)`, NOT marked processed |
| Production registration | `publisher.register_consumer("sla.breached", sla_breach.consume)` (main.py:194) |
| `execute_job` / S6 | **bypasses** — writes Notification directly |
| Classification | **production / legacy** |

## 3. Consumer audit — compliance_check

| Aspect | Finding |
|---|---|
| Source module | `backend/infrastructure/consumers/compliance_check_consumer.py` — `ComplianceCheckConsumer(BaseConsumer)` |
| Registered event types | `compliance.check_failed` (main.py:198), `compliance.check_passed` (main.py:202 — logged, no side effect) |
| Producers | `ComplianceService._emit_compliance_event` (compliance_service.py:360) |
| Payload schema (v1) | `deal_id`, `organization_id: str\|null`, `current_status`, `target_status`, `lifecycle_stage\|null`, `timestamp`, `reasons: list\|null` (check_failed) |
| Org availability | payload `organization_id` present (nullable, compliance_service.py:371) — no producer change needed |
| Retry/idempotency | BaseConsumer dedup only |
| Side effects | 1 × `notifications` row (`notification_type="compliance_check_failed"`, pending) |
| Hardcoded recipient | **YES** — `5055acf6-…` |
| Direct table writes / tx / audit | same legacy pattern as sla_breach (direct `Notification`, consumer-owned commit, structlog only) |
| `execute_job` / S6 | bypasses |
| Classification | **production / legacy** |

## 4. Consumer audit — checkpoint_reminder

| Aspect | Finding |
|---|---|
| Source module | `backend/infrastructure/consumers/checkpoint_reminder_consumer.py` — `CheckpointReminderConsumer(BaseConsumer)` |
| Registered event types | `checkpoint.completed` (main.py:206) |
| Producers | `CheckpointService._emit_checkpoint_event` (checkpoint_service.py:278) |
| Payload schema (v1) | `deal_id`, `organization_id: str\|null`, `checkpoint_key`, `stage`, `label`, `description\|null`, `is_required: bool`, `completed_by\|null`, `evidence\|null` |
| Org availability | payload `organization_id` present (nullable, checkpoint_service.py:293) — no producer change needed |
| Retry/idempotency | BaseConsumer dedup only |
| Side effects | 1 × `notifications` row (`notification_type="checkpoint_completed"`, pending) |
| Hardcoded recipient | **YES** — `5055acf6-…` |
| Direct table writes / tx / audit | same legacy pattern |
| `execute_job` / S6 | bypasses |
| Classification | **production / legacy** |

## 5. Producer payload verification (part of audit)

| Event | Producer | Org in payload | Version | Action needed |
|---|---|---|---|---|
| `sla.breached` / `sla.warning` | sla_service.py:243 | ✅ nullable | v1 | none — adapter resolves org explicitly; org-less → skip+audit |
| `compliance.check_failed` / `check_passed` | compliance_service.py:360 | ✅ nullable | v1 | none (S8b) |
| `checkpoint.completed` | checkpoint_service.py:278 | ✅ nullable | v1 | none (S8c) |
| `deal.status_changed` | deal_lifecycle_service.py:214 | ✅ nullable | v1 | not consumed by these 3 consumers (DealTimelineConsumer, B1 1.5); policy-registered for future wiring |

**Conclusion:** all producers already carry `organization_id` in the payload (backward-compatible additive field, landed earlier). **No producer change and no event version bump needed.** The consumer adapter uses the payload org explicitly and NEVER infers through `deals.organization_id` (nullable, E2/B2 — join-org-scope is unprovable). Org-less event → skip + audit (never org-less automation work, I17).

## 6. sla_breach migration (this commit — S8a)

**Key semantic:** the sla_breach consumer is an **event-driven SLA breach signal** (`sla.breached` from SLAService when the deadline passes). It is NOT the periodic scanner — the scanner is `sla-overdue-checker` (R5/P6, registered but not `schedule_job()`'d; NOT closed here). The consumer must NOT recompute canonical SLA deadlines (SLAService/deal_slas owner).

Frozen policy (policy.py `POLICY_REGISTRY["sla.breached"]`): `ESCALATION` task (HIGH) + `TRIGGER_ESCALATION` (level 1) + `EXPIRE_SOURCE_TASK` (deferred — the payload carries no source-task identity; lands with later policy wiring).

### Stage A — compatibility adapter
`backend/infrastructure/consumers/sla_breach_adapter.py` — `SLABreachB5Adapter`, ports-injected (TaskOrchestrator S1, S6 attempt creator, AuditWriter, Clock). Preserves the inbound event contract (same payload fields); validates/resolves org explicitly; translates to the frozen B5 command/work descriptors:
- ESCALATION task key (ID1): `task:ESCALATION:{deal_id}:{stage_key}:{trigger_event_id}`
- escalation work key (ID1): `escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}` (frozen format; the S6 `EscalationExecutionHandler` parses it)

### Stage B — dual-path testability
Legacy path behind `b5_enabled=False` (default), B5 path behind the flag. Exactly ONE path active per production event. Tests exercise both on isolated fixtures.

### Stage C — B5 runtime path
`sla.breached` → consumer adapter → org resolve → idempotent ESCALATION task (S1, one tx) → durable execution attempt via S6 `create_attempt` (`UNIQUE(job_key, attempt)`, ID2) → S6 dispatch/`execute_claimed_work` → `EscalationExecutionHandler` → `EscalationService.trigger_escalation` (escalation + durable NotificationRequest via S7 gateway + `escalation.triggered` outbox event + audit, ONE tx). Notification dedup (N4): the trigger job_key IS the request dedup_key → repeated triggers never duplicate requests.

### Stage D — rollback
Disable `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` → legacy path resumes; no schema rollback; B5 rows simply stop being created.

### Idempotency key
`escalation:{deal_id}:{stage_key}:1:{event_id}` (frozen escalation format — ID1) for the durable work; `task:ESCALATION:{deal_id}:{stage_key}:{event_id}` for the task. Replay-stable (event_id is immutable across redeliveries). `sla:breach:{sla_id}` (primitives.py) remains the canonical consumer-level key for future registry use.

### Org
Explicit from `payload.organization_id` before ANY work creation; org-less → skip + audit (`sla_breach_b5_skip_no_org`); cross-org mismatch on an existing attempt → skip + audit (`sla_breach_b5_skip_org_mismatch`).

### Hardcoded recipient
Removed from the new B5 path by construction (S4 notification request carries the resolved recipient or NULL; SYSTEM_USER_ID never written — I28/ADR-054 §2.9, gateway rejects it). Legacy code untouched until rollout.

## 7. Tests (S8a)

`backend/tests/unit/automation/test_sla_breach_adapter.py` (adapter, ~10) + `backend/tests/unit/consumers/test_sla_breach_consumer_b5.py` (routing/flag, ~5): flag OFF → legacy; flag ON → B5; one event → one Automation outcome; duplicate event → no duplicate task/attempt; replay → stable; cross-org mismatch skip; org missing skip; canonical SLA identity (frozen keys); durable S6 attempt idempotency; notification dedup key chain (job_key = dedup_key source); rollback to legacy; mixed-deployment contract compatibility; config default False.

## 8. compliance_check migration (S8b)

**Key semantic:** the compliance_check consumer is an event-driven **gate-failure signal** (`compliance.check_failed` from `ComplianceService._emit_compliance_event`, compliance_service.py:360). Automation does NOT own compliance evaluation — the check result (failed/passed, current/target status, reasons) arrives in the event payload and is consumed read-only. No writes into `compliance.organization_profiles`, no compliance logic duplication.

**What the B5 path creates:** a **COMPLIANCE_REVIEW task (HIGH)** — the frozen policy (`policy.py` `POLICY_REGISTRY["compliance.check_failed"]`) is CREATE_TASK only, and plan §10 defines the semantics as "execute once (создание COMPLIANCE_REVIEW задачи); повторная доставка события → dedup + job_key". NO notification request, NO escalation, NO reminder: the task IS the automation outcome, so there is no deferred S6 work (unlike sla_breach) and no NotificationRequest (N4 N/A on this path). `compliance.check_passed` has no policy entry → **NO_ACTION** (the legacy "logged, no side effect" contract is preserved). Behavior is NOT expanded at migration time.

### Stage A — compatibility adapter
`backend/infrastructure/consumers/compliance_check_adapter.py` — `ComplianceCheckB5Adapter`, ports-injected (TaskOrchestrator S1, AuditWriter, Clock, TaskOrgResolver). Preserves the inbound event contract (same payload fields); validates/resolves org explicitly; translates to the frozen B5 command descriptor:
- COMPLIANCE_REVIEW task key (ID1): `task:COMPLIANCE_REVIEW:{deal_id}:{target_status}:{trigger_event_id}` (target_status = the blocked transition target — the workflow "stage" being reviewed; deterministic and immutable in the payload).

### Stage B — dual-path testability
Legacy path behind `b5_enabled=False` (default), B5 path behind `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED`. Exactly ONE path active per production event. Tests exercise both on isolated fixtures.

### Stage C — B5 runtime path
`compliance.check_failed` → consumer adapter → org resolve → idempotent COMPLIANCE_REVIEW task (S1, HIGH, one tx; `create_task` returns the EXISTING task id for a duplicate job_key, ID5). No notification is written on this path — the hardcoded recipient is removed by construction (I28/ADR-054 §2.9).

### Stage D — rollback
Disable `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED` → legacy path resumes; no schema rollback; B5 rows simply stop being created.

### Idempotency key
`task:COMPLIANCE_REVIEW:{deal_id}:{target_status}:{event_id}` (frozen task format — ID1) for the task. Replay-stable (event_id is immutable across redeliveries). Layered with BaseConsumer dedup (event_id) + repository UNIQUE(job_key) backstop (ID5). Org namespace: the task carries the org snapshot (I17); a pre-existing task for the same job_key under a different org → skip + audit (`compliance_check_b5_skip_org_mismatch`) BEFORE any write (global UNIQUE(job_key) would reject a second insert).

### Org
Explicit from `payload.organization_id` before ANY work creation; org-less → skip + audit (`compliance_check_b5_skip_no_org`); cross-org mismatch on an existing task → skip + audit (`compliance_check_b5_skip_org_mismatch`).

### Hardcoded recipient
Removed from the new B5 path by construction (no notification is written at all — CREATE_TASK only; SYSTEM_USER_ID never written). Legacy code untouched until rollout.

### Stable when Compliance dependency unavailable
The B5 path depends only on the event payload + the B5 runtime (DB). If the runtime raises (DB down, repository error), the consumer returns a retryable failure, rolls the session back and does NOT mark the event processed — the publisher loop never crashes with a poison event and replay is safe.

## 9. Tests (S8b)

`backend/tests/unit/automation/test_compliance_check_adapter.py` (12, adapter) + `backend/tests/unit/consumers/test_compliance_check_consumer_b5.py` (12, routing/flag): flag OFF → legacy; flag ON → B5; check_passed → NO_ACTION (pass/no-action case); check_failed → COMPLIANCE_REVIEW task (failed-check action case); one event → one outcome; duplicate event → same task id; replay → stable; foreign-org mismatch → skip+audit; missing org → skip+audit; no notification/NotificationRequest written on the B5 path (N4 N/A — nothing to dedup); rollback to legacy; legacy/new contract equivalence (payload org/target carried unchanged); Compliance dependency unavailable → retryable failure + rollback + not marked; config default False.

## 10. checkpoint_reminder migration (S8c)

**Key semantic:** the checkpoint_reminder consumer is an event-driven **checkpoint-completion signal** (`checkpoint.completed` from `CheckpointService._emit_checkpoint_event`, checkpoint_service.py:278). Automation does NOT own checkpoint evaluation — the completion facts (checkpoint_key, stage, label, is_required, completed_by, evidence) arrive in the event payload and are consumed read-only. No writes into workflow/checkpoint tables (I24); the frozen policy (`policy.py` `POLICY_REGISTRY[\"checkpoint.completed\"]`) is ADVANCE_READY_HINT only — read-only W2 hint, **NO CREATE_TASK**.

**What the B5 path creates:** a **STAGE_ENTRY reminder (S3, PENDING)** — the frozen policy outcome is a reminder/notification, NOT a task. The reminder is scheduled to the deal's **resolved recipient** (N3 — never hardcoded; the legacy `5055acf6-…` constant is NOT used on the B5 path) with the v1 send_at anchor `now + CHECKPOINT_REMINDER_SEND_DELAY` (24 h — deterministic; the v1 WorkflowGateway exposes no checkpoint deadline read, documented choice; a real deadline anchor lands with the WorkflowGateway deadline read). The notification itself is produced LATER by the S3/S7 runtime: `send_reminder` (CAS PENDING → SENT) writes the durable NotificationRequest (S7 N1) + `reminder.sent` outbox event + audit in ONE transaction (dedup key = `reminder:send:{reminder_id}`, N4). Nothing is expanded at migration time.

**Obsolete-reminder suppression** (completed checkpoint ⇒ stage progress): a PENDING stage reminder whose deal already advanced must never fire — covered by the S6 `ReminderExecutionHandler` (`send_reminder` on a CANCELLED reminder raises `InvalidLifecycleTransition` → `obsolete()`, terminal; CANCELLED == suppressed, freeze §4.2). Cancel is CAS + idempotent (M8). The adapter does NOT duplicate that logic — it only schedules.

**Recipient (N3, I28/ADR-054 §2.9):** the adapter resolves the recipient through the `RecipientResolver` port. Production: a DealGateway-shaped session read (`deals.created_by` — the deal creator; NOT NULL), wired in `build_checkpoint_reminder_b5_adapter`. Unresolvable recipient → skip + audit (`checkpoint_reminder_b5_skip_no_recipient`).

### Stage A — compatibility adapter
`backend/infrastructure/consumers/checkpoint_reminder_adapter.py` — `CheckpointReminderB5Adapter`, ports-injected (ReminderService S3, RecipientResolver, AuditWriter, Clock, ReminderOrgResolver). Preserves the inbound event contract (same payload fields); validates/resolves org explicitly; translates to the frozen B5 command descriptor:
- STAGE_ENTRY reminder key (ID1): `checkpoint:{checkpoint_id}:{reminder_occurrence}:{handler_version}` = `checkpoint:{checkpoint_uuid}:1:v1` — checkpoint_id = the event aggregate (EventAdapter maps entity_id → aggregate_id; the checkpoint UUID). Replay-stable (aggregate/event ids immutable across redeliveries).

### Stage B — dual-path testability
Legacy path behind `b5_enabled=False` (default), B5 path behind `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED`. Exactly ONE path active per production event. Tests exercise both on isolated fixtures.

### Stage C — B5 runtime path
`checkpoint.completed` → consumer adapter → deal/org gates → frozen key → cross-org guard → recipient resolution → idempotent STAGE_ENTRY reminder (S3, one tx; `schedule_reminder` returns the EXISTING reminder id for a duplicate job_key, ID5). Later: S6 dispatch → `ReminderExecutionHandler` → `send_reminder` (S3 CAS + durable NotificationRequest via S7 gateway + `reminder.sent` outbox event + audit, ONE tx). Notification dedup (N4): the send job_key (`reminder:send:{reminder_id}`) IS the request dedup_key.

### Stage D — rollback
Disable `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED` → legacy path resumes; no schema rollback; B5 rows simply stop being created.

### Idempotency key
`checkpoint:{checkpoint_id}:1:v1` (frozen format — ID1) for the reminder. Layered with BaseConsumer dedup (event_id) + repository UNIQUE(job_key) backstop (ID5). Org namespace: the reminder carries the org snapshot (I17); a pre-existing reminder for the same job_key under a different org → skip + audit (`checkpoint_reminder_b5_skip_org_mismatch`) BEFORE any write (global UNIQUE(job_key) would reject a second insert).

### Org
Explicit from `payload.organization_id` before ANY work creation; org-less → skip + audit (`checkpoint_reminder_b5_skip_no_org`); cross-org mismatch on an existing reminder → skip + audit (`checkpoint_reminder_b5_skip_org_mismatch`).

### Reminder type
`STAGE_ENTRY` — the ONLY addition-compatible value: `automation_reminders.reminder_type` CHECK = `('SLA_WARNING','STAGE_ENTRY')` (migration 049); **migration 057 is FORBIDDEN** (frozen schema, S8 scope guard). Semantically correct for a stage-progress nudge.

### Hardcoded recipient
Removed from the new B5 path by construction (recipient resolved per deal via `RecipientResolver`; SYSTEM_USER_ID never written — I28/ADR-054 §2.9, gateway rejects it). Legacy code untouched until rollout.

### Stable when Automation dependency unavailable
The B5 path depends only on the event payload + the B5 runtime (DB). If the runtime raises (DB down, repository error), the consumer returns a retryable failure, rolls the session back and does NOT mark the event processed — the publisher loop never crashes with a poison event and replay is safe.

## 11. Tests (S8c)

`backend/tests/unit/automation/test_checkpoint_reminder_adapter.py` (17, adapter) + `backend/tests/unit/consumers/test_checkpoint_reminder_consumer_b5.py` (11, routing/flag): checkpoint.completed → STAGE_ENTRY reminder (org snapshot I17, resolved recipient N3, v1 send_at anchor now+24h, frozen trigger identity, correlation chain I4); frozen key `checkpoint:{checkpoint_id}:1:v1` (ID1); duplicate event → same reminder id (ID5); replay → stable; out-of-order checkpoint events → both scheduled, no clobbering; completed checkpoint → obsolete reminder suppressed (S3 CAS cancel + InvalidLifecycleTransition on send → never fires, no NotificationRequest); duplicate after cancel → same row (ID5); NotificationRequest path (S3 send → S7 N1, once, dedup N4; re-send rejected); NO workflow writes (I24 — schedule is INSERT + audit only, plan §5.3); cross-org mismatch → skip+audit; missing org → skip+audit; missing deal → skip+audit; unresolvable recipient → skip+audit (N3); correlation propagated + uuid5 fallback deterministic; audit writer optional + UTC-aware; flag OFF → legacy; flag ON → B5; flag ON without builder → retryable RuntimeError; flag default OFF; one event → one outcome; duplicate event → dedup (neither path runs); replay stable; rollback to legacy; Automation dependency unavailable → retryable failure + rollback + not marked; mixed-deployment contract (payload org/deal/checkpoint_key carried unchanged); B5 outcome surfaces org + frozen key; config default False.

## 12. M3 coexistence fleet evidence + G6 evaluation (S8d)

> Slice: **S8d** (4/4) — fleet coexistence tests, docs, Gate G6 evaluation.
> Branch: `feature/b5-business-automation` · HEAD `da33085` → S8d commit (automation + consumers 841, DB head 056).

### 12.1 M3 coexistence contract — fleet-level proof

`backend/tests/unit/consumers/test_consumers_coexistence.py` (18 tests) proves the M3 single-active-path contract **as a fleet** of all three migrated consumers (per-consumer routing is already covered in the S8a–S8c B5 files):

| # | Test group | Contract proven |
|---|------------|-----------------|
| 1–4 | Flag matrix (all OFF / one ON ×3 / two ON / three ON) | exactly ONE path per consumer per event: OFF → legacy (`Notification` row, B5 builder never called); ON → B5 (adapter.process, no legacy `session.add`); flagged consumers only |
| 5 | Duplicate event → dedup | BaseConsumer dedup: neither path runs |
| 6 | Registration uniqueness (AST) | each B5 consumer registered exactly once per event type (main.py pinned by AST); no unexpected registrations |
| 7 | No recursive loops | B5 outbox event types (`contracts.py` `EVENT_*`) NOT in publisher `EVENT_TYPES`; consumer modules never publish/emit |
| 8–9 | Scheduler dispatch bounded | one `run_once` = one bounded batch (2/2/1/0), no endless loop; claiming-disabled → `CLAIMING_DISABLED` skip |
| 10 | S6 durable claiming | duplicate event → same attempt (ID2/ID5); repeat execute → stable `NO_OP_IDEMPOTENT_SUCCESS` (ID3) |
| 11–12 | S7 dedup (real gateway, SQLite) | same dedup_key → same row id, 1 row (N4); different key → 2 rows |
| 13–14 | Org membership integration (I27) | automation ports re-export canonical org ports (same object identity); runtime `RolePoolResolverService` structurally satisfies frozen `RolePoolResolver` Protocol |
| 15–18 | Per-flag split + app import | `import main` OK |

Run: `PYTHONPATH=. backend/.venv/bin/python -m pytest backend/tests/unit/automation/ backend/tests/unit/consumers/ --asyncio-mode=auto -q` → **841 passed** (823 + 18; 0 failures). `PYTHONPATH=.:backend python -c "import main"` → OK. `alembic heads` → **056_notification_request_fields** (single head).

### 12.2 Per-consumer migration table (3 flags, all OFF)

| Consumer | Flag (env) | B5 path creates | Legacy path (OFF) |
|----------|------------|-----------------|-------------------|
| sla_breach | `AUTOMATION_CONSUMER_SLA_BREACH_ENABLED` | ESCALATION task (S1, HIGH) + durable S6 attempt → escalation chain (S4) → NotificationRequest (S7 N1) | `notifications` row, hardcoded `5055acf6-…` |
| compliance_check | `AUTOMATION_CONSUMER_COMPLIANCE_CHECK_ENABLED` | COMPLIANCE_REVIEW task (S1, HIGH) — CREATE_TASK only, no notification | `notifications` row, hardcoded `5055acf6-…` |
| checkpoint_reminder | `AUTOMATION_CONSUMER_CHECKPOINT_REMINDER_ENABLED` | STAGE_ENTRY reminder (S3) → later NotificationRequest (S7 N1, dedup `reminder:send:{id}`) | `notifications` row, hardcoded `5055acf6-…` |

### 12.3 Idempotency matrix

| Consumer | Consumer-level | job_key (ID1) | DB backstop (ID5) | Execution (S6) | Notification (N4) |
|----------|----------------|---------------|-------------------|----------------|-------------------|
| sla_breach | BaseConsumer dedup | `escalation:{deal}:{stage}:1:{event_id}` / task `task:ESCALATION:{deal}:{stage}:{event_id}` | UNIQUE(job_key); `create_attempt` idempotent (ID2); `find_success` (ID3) | UNIQUE(job_key, attempt); repeat → NO_OP | trigger job_key = dedup_key |
| compliance_check | BaseConsumer dedup | task `task:COMPLIANCE_REVIEW:{deal}:{target}:{event_id}` | UNIQUE(job_key); `create_task` → existing id | N/A (CREATE_TASK only) | N/A (no notification on path) |
| checkpoint_reminder | BaseConsumer dedup | `checkpoint:{checkpoint_id}:1:v1` | UNIQUE(job_key); `schedule_reminder` → existing id | S6 → `ReminderExecutionHandler` (obsolete suppression) | `reminder:send:{reminder_id}` |

### 12.4 Org payload status

All producers (`sla.breached` sla_service.py:243, `compliance.check_failed/passed` compliance_service.py:360, `checkpoint.completed` checkpoint_service.py:278) carry `organization_id` (nullable) in the payload — additive, backward-compatible, **no producer change / event version bump needed** (audit §5). B5 adapters resolve org EXPLICITLY from payload (I17), never through `deals.organization_id` (E2/B2); org-less → skip+audit; cross-org mismatch → skip+audit before any write.

### 12.5 Hardcoded recipient status (N5)

**0 hardcoded recipients in production B5 paths** — the three adapters never write SYSTEM_USER_ID (I28/ADR-054 §2.9; gateway rejects it; checkpoint path resolves N3 recipient per deal). **Legacy disabled paths still contain `5055acf6-…`** (sla_breach_consumer.py:161, compliance_check_consumer.py:164, checkpoint_reminder_consumer.py:169) + config.py:77 + organization/domain/models.py:24 — **global removal NOT claimed** (legacy kept until flag rollout, G6/G7 scope guard).

### 12.6 Notification delivery limitation

Provider delivery **DEFERRED** (D3, B5.6+): no delivery worker / provider integration / `sent/delivered/failed` status loop. B5 path persists durable NotificationRequest rows (N1, `notifications`, 056) — delivery is a contract OUTSIDE Automation. `AUTOMATION_NOTIFICATION_REQUESTS_ENABLED` / `AUTOMATION_NOTIFICATION_DISPATCH_ENABLED` — False.

### 12.7 R5 status

**OPEN (P6)** — NOT closed by S8d: `sla-overdue-checker` registered but not `schedule_job()`'d; `AUTOMATION_SLA_SCANNING_ENABLED=False`. Recommended next slice: P6 SLA/R5 remediation.

### 12.8 Gate G6 evaluation (SPLIT)

| Gate | Verdict | Basis |
|------|:-------:|-------|
| **G6-runtime** | **PARTIAL (caveat)** | (1) membership provider **operational** ✅ (`build_membership_read_ports` → MembershipQueryService + RolePoolResolverService, verified G0-B; BUT test-only callers, not wired into production runtime); (2) RolePoolResolver **integrated** ✅ structurally (I27 re-export identity + Protocol conformance test); (3) **assign_* has REAL production caller path ❌** — automation `AssignmentService.assign_explicit/assign_role_pool/assign_deal_scoped/reassign_task` have **0 production callers**: sla_breach/compliance_check adapters build `TaskOrchestratorService` WITHOUT `assignment_service` (default None → `create_task` with no `assignment_decision`); the only production `AssignmentService()` (sprint8.py:34) is the LEGACY `backend.services.autonomous_services` class; `AUTOMATION_ASSIGNMENT_STRATEGY=deal_scoped`. → runtime mechanics closed; assignment integration (membership wiring + callers) → P6 |
| **G6-architecture** | **OPEN** | ADR-054 remains **Draft** (formal review pending, plan §19); ADR-043 Draft (B1–B6, R10); B5.5 verified delivery on gate G8 not performed. Acceptance of ADR-054 — after formal review + B5 G6 |

**NOT collapsed**: G6-runtime and G6-architecture are separate verdicts (runtime mechanics close; architecture review and assign_* callers do not).
