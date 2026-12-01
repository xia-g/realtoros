# VERIFY P-5 — минимальный граф стадий сделки

| Поле | Значение |
|---|---|
| Пункт | `P-5` |
| Критерий | Owner одобрил 4–5 стадий вперёд; критический blocker `p0-6-g-deal-lifecycle-transitions` закрывается переходом к утверждённому графу, DDL не меняется |
| Команда | `tests/target/test_domain_aggregates.py`, `tests/target/test_application_services.py`, `tests/target/test_api_routes.py`, `tests/integration/f2/test_deployed_api_persistence.py`, `tests/integration/f2/test_deal_tenant_scope.py`; затем полный `tests/target + tests/integration` в обоих режимах CO-6 |
| Результат | 34 passed (точечно); Mode 1 — 167 passed; Mode 2 — 160 passed, 7 skipped; `backend/tests/unit` — 3077 passed, 11 skipped |
| Повтор | точечный набор — 2 прогона после правок, стабильно; режимы — по одному прогону на свежей БД |
| Регрессии | `backend/tests/unit` (3077 passed) — без новых падений против базовой линии |
| Состояние | DDL не менялся (`git diff -- backend/migrations` пуст); временных объектов нет |
| Вердикт для R1 | **PASS с оговоркой** — см. «Открыто» |

## Утверждённый граф

```
INITIATION -> VERIFICATION -> MORTGAGE -> REGISTRATION -> CLOSING -> COMPLETED -> ARCHIVED
     \__________ CANCELLED (из любой рабочей стадии) ___________/
```

Пропуск (`INITIATION -> CLOSING`), назад (`VERIFICATION -> INITIATION`) и любой
выход из `ARCHIVED`/`CANCELLED` кроме `ARCHIVED` отклоняются. Неизвестная стадия
(`ESCROW`) — отдельная ошибка.

## Найдено ревью и исправлено

1. **Под NOBYPASSRLS одобренный переход падал 500.** `advance_status()` коммитит
   свою транзакцию, а `app.bind_session()` ставит transaction-local GUC —
   последующий INSERT в `outbox.outbox_events` отклонялся политикой
   `tenant_isolation_hard`. Исправлено повторным `bind_sqlalchemy_session` перед
   постановкой события (`backend/api/deals.py`). Доказательство: Mode 2 до фикса
   — 2 failed (`new row violates row-level security policy "tenant_isolation_hard"`),
   после — 160 passed.
2. **`allowed_next` всегда пустой.** Эндпоинт не сообщал клиенту, куда можно
   двигаться. Теперь отдаёт следующие стадии графа в статусах ADR-042.
   Тест: `sorted(body["allowed_next"]) == ["cancelled", "mortgage"]`.
3. **`PATCH /status` не обновлял `version`, `updated_at`, `updated_by`.**
   Стадия менялась при `version = 1` навсегда, дашборды и SLA читали старое
   `updated_at`, автор изменения терялся. Исправлено: смена стадии бампит
   `version` через санкционированное окно сеттера, `updated_at` ставится,
   `updated_by` берётся из доверенного `user_id`, а не из `body.actor`.
   Тест: `version == 2`, `updated_by == tenant.user_id`.

## Открыто (не блокирует пункт, нужно решение Owner)

- Два входа смены стадии — `PATCH /deals/{id}/status` (ORM, `advance_status`)
  и `POST /deals/{id}/advance-stage` (доменный агрегат). Оба подчиняются графу,
  но событие outbox, расчёт версии и ответы у них разные; свести к одному входу —
  отдельный пункт `p1-0-single-stage-entry`.
## Независимый verdict (a956fce, 2026-12-01)

Antigravity review проведён на HEAD `a956fce`: вердикт **VERIFIED**. Пункты 1, 2,
4, 6, 7 подтверждены тестами `test_deal_status_atomic.py`,
`test_stage_single_entry.py`, `test_tenant_membership_single_mechanism.py`,
`test_login_tenant_mint.py::test_login_on_nobypassrls_connection_fails_closed`;
canonical-only БД без `deal_workflows` — через `_legacy_store_available()`.
Пункт 9: миграции 092 в коммите нет, `fn_retire_old_partitions` не запускается,
DDL freeze сохраняется. Четыре файла с docstring в коммит не входят.

Повторная приёмка на `a956fce`: Mode 1 — 24 passed, Mode 2 — 19 passed / 5 skipped
(подробности в `VERIFY_P-4.md`). Свидетельства:
`ev-p1-0-p45-independent-verdict-a956fce-20261201`,
`ev-p1-0-p45-acceptance-a956fce-20261201`.

Пункт из первого ревью про два входа смены стадии закрыт коррекцией P45-IR-02:
оба рабочих маршрута (`PATCH /deals/{id}/status`, `POST /deals/{id}/workflow/advance`)
идут через `DealApplicationService.advance_status`, а legacy-handler
`/advance-stage` не смонтирован в production-роутере и отвечает 405
(`backend/app/router.py:143`).
