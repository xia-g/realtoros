# Remediation Gate R1 — Pilot 01: B5 consumer chain (sla.breached → NotificationRequest)

Статус: ЗАКРЫТ — verdict R1: PASS (2026-08-29, документальная фиксация; см. §6).
Дата: 2026-08-28
Автор: Operator (на основе read-only анализа deleg_a408c2d2 + deleg_009833b3)

## 0. Резюме первопричины (доказано, raw evidence)

Цепочка sla.breached → B5 consumer → task НЕ выполнялась по одной причине:

- `public.deals.organization_id` у deal 34780643-ce43-4b59-9c94-b2f8ff81be1c = NULL
- `_emit_sla_event` (backend/services/sla_service.py:308) кладёт `organization_id: null` в payload
- `SLABreachB5Adapter.process` (backend/infrastructure/consumers/sla_breach_adapter.py:158-164) по правилу I17:
  org-less событие → `ORG_MISSING_SKIPPED` + audit, task НЕ создаётся
- `consumer_processed_events`: `sla_breach | bc3cd7a0-... | 12:54:00.952` → событие помечено обработанным,
  retry невозможен (BaseConsumer.mark_processed вызывается после успешного _process)
- Все флаги AUTOMATION_* =1, readiness=ready → /health/automation healthy (health не отслеживает per-event результаты)

## 1. Вторичные дефекты, обнаруженные при сборе фактов

D2. sprint5.py POST /workflow/start — HTTP 500 (PydanticUserError):
    sprint5.py:32 `playbook_code: Optional[str] = None` без `from typing import Optional`
    при `from __future__ import annotations` (стр. 9) → TypeAdapter not fully defined.
    Плюс sprint5.py:52 playbook_code не передаётся в WorkflowService (playbook_id всегда NULL).
    Патч готовится: test/remediation-02-sprint5-workflow-start.patch.

D3. Нет API назначения organization_id сделке (PATCH /deals/{id}/status принимает только status/actor/reason).
    Нет организаций в БД: compliance.organization_profiles = 0 строк.

D4. Повторная эмиссия breach для уже breached SLA невозможна:
    sla_service.py:149 `if sla.status != "breached"` (check_overdue),
    sla_service.py:181 CAS at-most-once (emit_breach).
    Событие bc3cd7a0 уже обработано (org-less skip) — повторной доставки не будет.

## 2. План гейта R1 (шаги, каждый = точка остановки и approval)

### Фаза A — код (не влияет на прод-данные, требует рестарт сервиса)
- A1 [coder] Применить патч sprint5.py (import Optional + проброс playbook_code + идемпотентность).
      Артефакт: test/remediation-02-sprint5-workflow-start.patch, py_compile PASS.
- A2 [devops] git apply + sudo systemctl restart realtoros-api.service + /health 200.
- A3 [devops] POST /api/v1/deals/{id}/workflow/start {"playbook_code":"commercial"} → ожидаем HTTP 200,
      raw response, ровно 1 active workflow, playbook_id=7bf95aef-... (никаких дубликатов).

### Фаза B — данные (ТОЛЬКО после явного approval пользователя)
- B1 [devops] Создать org-профиль через PUT /api/v1/organizations/{uuid} (поддерживаемый API):
      body {name, entity_type, inn} — создаст строку в compliance.organization_profiles.
- B2 [devops] UPDATE public.deals SET organization_id='<org-uuid>' WHERE id='34780643-...'
      Прямого API нет (D3) — прямой UPDATE документируется как test-setup.
      (Альтернатива: добавить endpoint — архитектурное решение, отложено.)

### Фаза C — перегенерация breach (ТОЛЬКО после approval, т.к. затрагивает deal_slas)
- C1 [devops] UPDATE public.deal_slas SET status='pending', breached_at=NULL
      WHERE deal_id='34780643-...' AND stage_key='LEAD'
      (сброс статуса — документированный exception к at-most-once для test-повторного прогона;
       НЕ создаём новый SLA вручную, НЕ имитируем consumer).
- C2 [devops] POST /api/v1/deals/{id}/workflow/check_overdue?actor=pilot-test
      → ожидаем новое sla.breached СЛЕДУЮЩЕЕ в event_outbox с organization_id=<org-uuid> в payload.

### Фаза D — верификация цепочки (execution-only, raw evidence)
- D1 SELECT event_outbox — новое событие sla.breached (id, payload.organization_id, published_at).
- D2 SELECT consumer_processed_events — запись sla_breach для нового event_id.
- D3 SELECT automation.automation_tasks — РОВНО 1 строка по trigger_event_id/делу
      (job_key, status, organization_id). Если 0 или >1 → СТОП, гейт не пройден.
- D4 escalation: SELECT automation.automation_escalations — escalation TRIGGERED
      (job_key escalation:{deal_id}:{stage_key}:{level}:{trigger_event_id}, level, escalated_to).
- D5 execution: SELECT automation.automation_job_executions — attempt по job_key задачи
      со status='SUCCESS' (execution SUCCEEDED).
- D6 NotificationRequest: SELECT notifications — строка со status='PENDING'
      (escalation → NotificationRequest; user-visible acceptance point, см. §3 п.7).
- D7 Итог: полная B5 acceptance chain подтверждена:
      sla.breached → B5 consumer → exactly one automation.automation_task → escalation →
      execution SUCCEEDED → NotificationRequest(PENDING); все шаги с raw command/output.

## 3. Критерии PASS гейта R1

1. POST /workflow/start → HTTP 200 (D2/A3) с raw response и ровно 1 active workflow.
2. Новое sla.breached с organization_id в payload (C2/D1).
3. consumer_processed_events содержит sla_breach для нового event (D2).
4. automation.automation_tasks содержит РОВНО 1 строку (D3).
5. automation.automation_escalations содержит escalation TRIGGERED (D4).
6. automation.automation_job_executions содержит attempt со status='SUCCESS' (D5) — execution SUCCEEDED.
7. notifications содержит строку со status='PENDING' (D6) — NotificationRequest reached = B5 success
   (user-visible acceptance point; доставка по каналам — вне B5, N1).
8. Все шаги с raw command, stdout/stderr, exit code, реальными UUID.

### 3.1 Non-blocking note — task assignment / task claim (NOT PART OF B5 ACCEPTANCE)

- Task assignment / task claim: **NOT PART OF B5 ACCEPTANCE**. B5 acceptance chain заканчивается
  на NotificationRequest (PENDING) — assign/claim НЕ входят в контракт цепочки
  sla.breached → user-visible (STG-05 success criteria: «escalation достигает NotificationRequest»).
- P9 automation task API (`/api/v1/automation/*`, включая assign/claim endpoints): **DEFERRED / BACKLOG**
  (rollout-plan STG-10 — «Optional operations & API (P9) — DEFERRED»). Endpoints НЕ реализованы;
  plan §15 `automation.api` в config.py отсутствует; сервис-слой assignment реализован,
  но 0 production HTTP-вызовов (GAP-5).
- Service-layer assignment/claim: реализованы (AssignmentService S2: assign_explicit /
  assign_role_pool / assign_deal_scoped / reassign_task; task claim PENDING→IN_PROGRESS через
  task_repository.claim), НО публичный HTTP API намеренно отложен в P9.
- Поэтому: отсутствие `GET/POST /api/v1/tasks/{id}/assign` и `/api/v1/tasks/{id}/claim` —
  **NOT a Pilot 01 failure**. Assignment/claim НЕ тестировались в Pilot 01: они ИСКЛЮЧЕНЫ из
  acceptance contract («passed» ≠ «not part of acceptance»). Pilot 01 НЕ даёт verdict по assign/claim.

### 3.2 Execution-queue claim ≠ user task claim

- `claimed_by=worker:automation:*` (`automation_job_executions` — миграция 050; `notifications` —
  миграция 057) — **execution-queue claim**: durable claiming protocol (claim lease: claim_token /
  claimed_by / claimed_at / claim_expires_at; SKIP LOCKED) — execution worker'ы (S6, ND delivery)
  захватывают строки очереди для обработки. Это НЕ «пользователь взял задачу».
- User task claim (пользователь → automation task IN_PROGRESS) — операция P9 API-слоя, вне B5
  acceptance. Переход PENDING→IN_PROGRESS реализован на уровне репозитория, но публичного
  HTTP-контракта не имеет и в Pilot 01 не проверялся.

## 4. Риски и откат

- Р1: повторный check_overdue может не сэмитить событие из-за других guard'ов (проверено: sla_service.py:149
  единственный guard для check_overdue; после сброса status='pending' → пропустит).
- Р2: B5 adapter может skip снова, если org не прорезолвится из payload → проверить B1/B2 перед C.
- Р3: если automation.tasks создаст >1 строки — идемпотентность S1 нарушена → СТОП, отчёт.
- Откат: обратные UPDATE (deal_slas status='breached', deals.organization_id=NULL), удаление тестовых
  org-профиля и task'а (только при необходимости, с согласия).

## 5. Что НЕ делаем

- НЕ создаём automation.task вручную (нарушение execution-only).
- НЕ имитируем consumer.
- НЕ используем ручной INSERT deal_workflows как доказательство.
- НЕ трогаем уже исправленные endpoint/SLA части (checkpoint, check_overdue, SLA fix).

## 6. Итоговый verdict R1

**R1 — PASS ✅**

| Компонент | Verdict |
|-----------|---------|
| Infrastructure | PASS |
| Production migration 060 | PASS |
| Production schema | PASS |
| Restart/health | PASS |
| Pilot 01 B5 chain: workflow/start, playbook persistence, checkpoint/SLA, sla.breached, B5 consumer, exactly-one automation task, escalation, execution, NotificationRequest | PASS |
| Assignment / task claim | **DEFERRED P9** — NOT PART OF B5 ACCEPTANCE (не тестировались; исключены из acceptance contract, §3.1) |
| Pilot 01 blocker | **NONE** |
| Pilot 01 final acceptance | **PASS** |

Формулировка verdict'а: B5 chain — PASS (критерии §3 п.1–8); assignment/claim — НЕ PASS и НЕ FAIL,
а **NOT PART OF B5 ACCEPTANCE / DEFERRED P9** (backlog, STG-10). Отсутствие endpoints
`/api/v1/tasks/{id}/assign` и `/api/v1/tasks/{id}/claim` НЕ является дефектом Pilot 01 (§3.1).
