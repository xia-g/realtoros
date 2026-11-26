# Execution-only Gate — STG-09 Notification Delivery (ND1–ND5)

Статус: ПРЕДЛОЖЕН — NO-GO до GAP-3B (документальная подготовка, 2026-08-29).
Автор: Operator (факты: deleg_9927d0bb, read-only; методология: rollout-planning C11/C12, GAP-3 closure).
Место: исполняется ТОЛЬКО после явного approval пользователя на production actions.

## 0. Текущий статус (raw evidence)

- rollout-plan.md:771 (C16): STG-09 = **REQUIRES VALIDATION** (GAP-3B PENDING; C11 gate; NO-GO до real credential validation)
- rollout-plan.md:1227: **Вердикт: STG-09 = NO-GO** до прохождения GAP-3B (критерии 1–4; 5–10 частично unit-доказаны)
- /health/automation: delivery `{status: disabled, enabled: false, gate_blocked: false, provider_configured: false, provider_type: null, provider_production_ready: false, runtime_started: false, due_count: 0}`; requests `{pending_count: 2, oldest_request_age_seconds: 71168}`; readiness.warnings = `requests_without_delivery` (valid queue-only, STG-02 semantics)
- .env: 0 строк SMTP/DELIVERY/PROVIDER (delivery-флаги OFF по дефолту config.py:94-96)
- notification_delivery_attempts: 0 строк (delivery никогда не исполнялся)
- GAP-3A (SMTP adapter) CLOSED: `infrastructure/automation/smtp_notification_provider.py` + composition/health/metrics + tests + sandbox CLI
- Sandbox CLI: `backend/scripts/validate_smtp_delivery.py` — exit 0 ok / 2 config invalid / 3 probe failed / 4 send rejected
- Fail-closed guard (runtime_composition.py:416-453): delivery_requested ∧ provider is None → forced_disabled
- NotificationRequest 3fbdbac4 (escalation, pending, org=c5b3428e, deal=34780643): next_attempt_at=NULL, delivered_at=NULL, failure_classification='' — ждёт первого delivery-цикла

## 1. Блокер (внешний ресурс)

**GAP-3B (controlled validation) PENDING** — нужны РЕАЛЬНЫЕ SMTP endpoint + credentials:
процедура rollout-plan.md:1205-1210 (G6.6):
1. `SMTP_*` в `.env` (host, port, username, password, from_address)
2. probe без `--to`: `PYTHONPATH=. backend/.venv/bin/python backend/scripts/validate_smtp_delivery.py` → exit **0**, `auth_checked=true`
3. controlled send: `... --to <operator@...>` → exit **0**, `message_id=notification-<id>@<domain>`
4. секретов в выводе нет (log_safe)
5. evidence → G6.7 → только тогда STG-09 enableable

**БЕЗ GAP-3B STG-09 НЕ ВКЛЮЧАЕТСЯ (NO-GO).**

## 2. Acceptance criteria (после GAP-3B, по C11/C12/G6.7 — 10 пунктов)

| # | Критерий | Источник | Статус сейчас |
|---|----------|----------|---------------|
| 1 | provider production-ready marker (config valid ∧ TLS secure, plaintext never) | G6.7 / C11 | ⛔ ждёт GAP-3B |
| 2 | TLS verified (probe CERT_REQUIRED + hostname) | G6.7 | ⛔ ждёт GAP-3B |
| 3 | credentials valid (AUTH accepted) | G6.7 | ⛔ ждёт GAP-3B |
| 4 | controlled send accepted (message_id returned) | G6.7 | ⛔ ждёт GAP-3B |
| 5 | retry classification validated (unit + real) | G6.7 | ✅ unit / ⛔ real |
| 6 | no secret leakage (logs/health/metrics/CLI) | G6.7 | ✅ unit |
| 7 | health: provider_configured=true, gate_blocked=false, matrix_ok=true, status=healthy | G5.6 / C11 | ⛔ после enablement |
| 8 | delivery metrics visible (claimed/sent/backlog_age) | G5.6 / C11 | ⛔ после enablement |
| 9 | backlog understood (SQL snapshot pre-enablement) | C11 | ⚠️ выполнен (2 pending) |
| 10 | rollback flag tested (claim-first) | C11 | ⚠️ при enablement |

Успех по rollout-plan.md:330-331: PENDING → claim → provider send → ack; retry backoff (1/5/15 → max 3 → permanently_failed); recovery пере-claim'ит expired; **0 not_wired**; `backlog_age снижается; sent ≥ attempted − failed; 0 дубль-send`.
Abort (rollout-plan.md:332): not_wired; рост permanent_failure; дубли-отправки.

## 3. Разрешённые writes (ТОЛЬКО после approval)

Фаза 0 — GAP-3B (без включения delivery):
- [0.1] `.env`: добавить SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD (секрет, только env), SMTP_FROM_ADDRESS (+ опционально остальные SMTP_*)
- [0.2] `validate_smtp_delivery.py` probe (exit 0, auth_checked=true)
- [0.3] `validate_smtp_delivery.py --to <оператор>` controlled send (exit 0, message_id)
- [0.4] SELECT notification_delivery_attempts (ожидание 0 — CLI не пишет ledger) + journalctl за окно (нет секретов)
- Выход фазы: GAP-3B PASS evidence → только тогда STG-09 enableable

Фаза 1 — enablement (ТОЛЬКО после GAP-3B PASS + отдельный approval):
- [1.1] `.env`: NOTIFICATION_DELIVERY_ENABLED=1, NOTIFICATION_DELIVERY_CLAIMING_ENABLED=1, NOTIFICATION_DELIVERY_RECOVERY_ENABLED=1 (неразделимы), NOTIFICATION_PROVIDER=smtp
- [1.2] `sudo systemctl restart realtoros-api.service`
- [1.3] /health 200, /health/automation: provider_configured=true, gate_blocked=false, matrix_ok=true, status=healthy, runtime_started=true
- [1.4] journalctl: automation_delivery_runtime_configured (delivery_enabled/claiming_enabled/recovery_enabled/matrix_ok/gate_blocked/runtime_started)
- [1.5] Наблюдение: due_count растёт (2 pending строки), claimed/sent растут, backlog_age снижается, 0 not_wired, 0 дубль-send
- [1.6] SELECT notifications: 3fbdbac4 и 407a3c10 — статус sent/delivered, delivered_at установлен; notification_delivery_attempts: ровно 1 строка на каждую (или retryable_failed с backoff)
- Observation window: 72 ч+ (rollout-plan.md:328)

## 4. Raw evidence (обязательно для каждого шага)

- Полный stdout/stderr + exit code для CLI probe/send
- Полный /health/automation JSON до/после enablement
- journalctl-выдержки: automation_delivery_runtime_configured, notification_send_succeeded/retryable/permanent
- SQL: notifications (id, status, next_attempt_at, delivered_at, failure_classification, last_error), notification_delivery_attempts (все строки)
- Никаких «summary PASS» — только raw command + output

## 5. Rollback (claim-first, rollout-plan.md:333,681)

1. `.env`: NOTIFICATION_DELIVERY_CLAIMING_ENABLED=0 (первым — in-flight завершаются)
2. `.env`: NOTIFICATION_DELIVERY_ENABLED=0, NOTIFICATION_DELIVERY_RECOVERY_ENABLED=0
3. `sudo systemctl restart realtoros-api.service`
4. Проверка: delivery disabled, строки копятся PENDING (безопасно, как сейчас)
5. При необходимости: NOTIFICATION_PROVIDER=stub (или убрать SMTP_*)

## 6. Вердикт гейта сейчас

**NO-GO** — GAP-3B PENDING (реальные SMTP endpoint + credentials не предоставлены/не провалидированы; rollout-plan.md:1227).
Все код-предпосылки готовы: runtime wiring (main.py:479-506 → delivery_stack.acquire()), GAP-3A CLOSED, fail-closed guard, sandbox CLI, health-контракт читается корректно (disabled, не blocked).

## 7. Что НЕ делаем

- НЕ включаем delivery-флаги без GAP-3B PASS
- НЕ используем StubNotificationProvider для реальной доставки (NON-PRODUCTION, никогда не wire-ится)
- НЕ создаём вручную notification_delivery_attempts / не фейкаем sent
- НЕ меняем код/схему — только .env (с явным рациональным обоснованием) + рестарт
