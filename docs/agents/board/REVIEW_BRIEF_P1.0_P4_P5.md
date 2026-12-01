# Мини-сводка для ревьюера — P1.0, P-4 и P-5

Ветка: `opus/p0-6-green-suites` (последний коммит ветки указан в `git log`).
Ничего не смёржено, DDL/RLS не менялись, production не трогали.

## Коммиты этого цикла

| Коммит | Что |
|---|---|
| `d54956d` | P0.6-F: правки CO-1/CO-2/CO-3/CO-5, дефект maintenance-пути outbox, миграция 092 (`action VARCHAR(32)`) |
| `b0e69ff` | P-5: утверждённый граф стадий сделки + RLS-безопасный `PATCH /status` |
| `4a48260` | P-1/P-3/P-4: `GET /api/v1/dashboard/overview`, стартовая страница на реальных данных, негатив второго тенанта |
| `badc012` | Пакет ролей и доска P-1..P-5 с evidence, отчёты `VERIFY_P-4.md`/`VERIFY_P-5.md` |

## Что смотреть в первую очередь

1. `backend/domains/deal/models.py` — `APPROVED_STAGE_TRANSITIONS`. Граф: одна
   цепочка `INITIATION → VERIFICATION → MORTGAGE → REGISTRATION → CLOSING →
   COMPLETED → ARCHIVED`, `CANCELLED` — выход из любой рабочей стадии. Пропуск,
   движение назад и выход из `ARCHIVED`/`CANCELLED` отклоняются.
2. `backend/api/deals.py` — повторный `bind_sqlalchemy_session` после
   `advance_status()`: сервис коммитит свою транзакцию, а `app.bind_session`
   ставит transaction-local GUC, поэтому INSERT в `outbox.outbox_events`
   отклонялся политикой `tenant_isolation_hard` на NOBYPASSRLS-сессии.
3. `backend/application/deal_application_service.py` — `allowed_next` теперь из
   графа; `updated_at`/`updated_by` пишутся, `updated_by` берётся из доверенного
   `user_id`, не из `body.actor`.
4. `backend/models/deal.py` — смена стадии бампит `version` (оптимистическая
   блокировка в `app.deals`).
5. `backend/api/routes/dashboard.py` — агрегат по пяти таблицам с tenant-предикатом
   в SQL; денежный блок отдаёт `available=false` + причину, пока нет `accounting.*`.
6. `tests/integration/app/test_dashboard_overview.py` — тенант A (2 сделки/1.5M)
   и B (5 сделок/9M, другие стадии): каждый видит ровно свои числа.

## Воспроизведение

БД собирается заново из `canonical_schema_bootstrap.sql` + `090_outbox_definer_role.sql`
+ `091_outbox_definer_failure_path.sql` + `092_partition_maintenance_log_v2.sql`,
роль `realtoros_rls` (NOBYPASSRLS) получает гранты на все схемы, затем один прогон:

```
DATABASE_URL=<привилегированный DSN> REALTOROS_RLS_DSN=<realtoros_rls DSN> \
  pytest tests/target tests/integration -q          # Mode 1
DATABASE_URL=<realtoros_rls DSN> REALTOROS_RLS_DSN=<realtoros_rls DSN> \
  pytest tests/target tests/integration -q          # Mode 2
```

## Результаты прогонов

| Прогон | Результат |
|---|---|
| Mode 1 | 167 passed |
| Mode 2 | 160 passed, 7 skipped (механизм-тесты 42501, проходят в Mode 1) |
| `backend/tests/unit` | 3077 passed, 11 skipped |

**Важно:** каждый режим прогонялся на БД, собранной заново, по одному разу.
Повторный прогон на той же БД ломает `test_outbox_partitions_exist` и
`test_ensure_partitions_*`, потому что retire-тест удаляет текущие месячные
партиции — это состояние среды, а не дефект кода.

## Открытые вопросы к ревьюеру

1. Граф — предложение, а не выведенное из DDL правило: DDL фиксирует 8 значений
   `deal_stage` и не задаёт рёбер. Согласны ли вы с тем, что `CANCELLED → ARCHIVED`
   разрешён, а `COMPLETED → CANCELLED` нет?
2. Два входа смены стадии — `PATCH /deals/{id}/status` (ORM-путь) и
   `POST /deals/{id}/advance-stage` (доменный агрегат). Оба подчиняются графу, но
   различаются расчётом версии и побочными эффектами (outbox ставит только
   первый). Свести к одному входу — предлагаемый отдельный пункт
   `p1-0-single-stage-entry`; стоит ли делать это до ручного тестирования?
3. `PATCH /status` пишет `updated_by` из доверенного `user_id`, а поле `actor` в
   теле запроса остаётся неиспользуемым — оставить ли его для аудита причины?
4. Денежный блок дашборда: `available=false` — сознательная временная заглушка до
   подключения `accounting.*`. Достаточно ли этого для ручного тестирования
   остальных блоков?

## Ограничения этой проверки

- Antigravity review по P-4/P-5 не проводился.
- Вёрстка проверялась в браузере на 390 и 1440 px (0 обрезанного текста, без
  горизонтального переполнения), но инструмент помечает контраст даже у текста с
  контрастом 15:1 — эти флаги я дефектом не считаю и не утверждаю, что контраст
  идеален.
- На телефоне `Sidebar` фиксированно `w-56`: на дашборде колонка скрыта до `md`,
  остальные страницы (`/clients`, `/deals`) по-прежнему сжаты — нужен общий
  мобильный шелл отдельным пунктом.
