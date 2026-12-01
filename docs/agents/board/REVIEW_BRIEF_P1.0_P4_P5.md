# Мини-сводка для ревьюера — P1.0, P-4 и P-5

Ветка: `opus/p0-6-green-suites`, HEAD — см. `git log -1`.
Ничего не смёржено, DDL/RLS не менялись, production не трогали.

## Коммиты этого цикла

| Коммит | Что |
|---|---|
| `d54956d` | P0.6-F: правки CO-1/CO-2/CO-3/CO-5, дефект maintenance-пути outbox, миграция 092 (`action VARCHAR(32)`) |
| `b0e69ff` | P-5: утверждённый граф стадий сделки + RLS-безопасный `PATCH /status` |
| `4a48260` | P-1/P-3/P-4: `GET /api/v1/dashboard/overview`, стартовая страница на реальных данных, негатив второго тенанта |
| `badc012` | Пакет ролей и доска P-1..P-5 с evidence, отчёты `VERIFY_P-4.md`/`VERIFY_P-5.md` |
| `e973ca1` | Review brief P-4/P-5 (коммиты, воспроизведение, открытые вопросы) |
| `69c45b4` | P45-IR-01…10: один вход смены стадии с атомарной записью Deal+Outbox, tenant-предикат во всех workflow-маршрутах, единое правило `tid` ↔ membership, won/lost по `actual_closing_date`, bounded `asyncpg`-пул, login под NOBYPASSRLS, покрытие `xml_nested_block` |
| `f909359` | Приёмка на чистых БД, блокеры и readiness через native MCP |
| `7601df8` | Регистрация дефекта свипера, блок `DEF-P06F-OUTBOX-MAINT-001` |
| `a956fce` | Тестовая изоляция (`_deal_seed.py` — email из полного `user_id.hex`; maintenance-тесты не коммитят свипер и сохраняют bootstrap-партиции); ADR-058 и `WORK_ORDER_P2.0.md` |
| `14a7bc2` | Независимый verdict VERIFIED по `a956fce`; P-4/P-5 закрыты как `VERIFIED`; `blk-p45-independent-verdict` закрыт |

## Что смотреть в первую очередь

1. `backend/application/deal_application_service.py` (`advance_status`) — сделка
   и outbox пишутся в одной транзакции, сервис сам не коммитит; откат при отказе
   `INSERT` в `outbox.outbox_events`.
2. `backend/domains/deal/models.py` — `APPROVED_STAGE_TRANSITIONS`: цепочка
   `INITIATION → VERIFICATION → MORTGAGE → REGISTRATION → CLOSING → COMPLETED →
   ARCHIVED`, `CANCELLED` — выход из рабочей стадии; `CANCELLED → ARCHIVED`
   разрешён, `COMPLETED → CANCELLED` запрещён; пропуски и движение назад
   отклоняются.
3. `backend/api/deals.py`, `backend/app/router.py` — единственный вход смены
   стадии (`/advance-stage` отвечает 405), повторный `bind_sqlalchemy_session`
   после смены транзакции (transaction-local GUC под RLS).
4. `backend/application/workflow_application_service.py` — tenant-предикат во всех
   read-путях; legacy `deal_workflows` проверяется через `to_regclass`, снапшот
   строится из `app.deals`.
5. `backend/api/routes/dashboard.py` — агрегат с tenant-предикатом в SQL, won/lost
   по `actual_closing_date`; денежный блок `available=false` + причина, пока нет
   `accounting.*`.
6. `tests/integration/app/test_dashboard_overview.py` — тенант A (2 сделки/1.5M) и
   B (5 сделок/9M): каждый видит ровно свои числа в обе стороны.
7. `tests/integration/app/_deal_seed.py`, `tests/integration/database/test_outbox_maintenance_functions.py`
   — исправление тестовой изоляции: уникальный email, свипер не коммитит,
   rollback возвращает bootstrap-партиции; assertions не ослаблены.

## Воспроизведение

БД собирается заново из `canonical_schema_bootstrap.sql` + `090_outbox_definer_role.sql`
+ `091_outbox_definer_failure_path.sql` + `092_partition_maintenance_log_v2.sql`,
роль `realtoros_rls` (NOBYPASSRLS) получает гранты на все схемы, затем:

```
DATABASE_URL=<привилегированный DSN> REALTOROS_RLS_DSN=<realtoros_rls DSN> \
  pytest tests/target tests/integration -q          # Mode 1
DATABASE_URL=<realtoros_rls DSN> REALTOROS_RLS_DSN=<realtoros_rls DSN> \
  pytest tests/target tests/integration -q          # Mode 2
SECRET_KEY=devsecret pytest backend/tests/unit -q
```

## Результаты прогонов (2026-12-01)

| Прогон | Результат |
|---|---|
| Mode 1, чистые БД `p45rev_a` | 177 passed |
| Mode 2, чистая БД `p45rev_b` | 170 passed, 7 skipped (механизм-тесты 42501, проходят в Mode 1) |
| `backend/tests/unit` | 3102 passed, 11 skipped |
| Целевая приёмка на `a956fce` (`p45ver_a`/`p45ver_b`) | Mode 1 — 24 passed; Mode 2 — 19 passed / 5 skipped |
| Миграция 092 на чистой БД (`co6_maint_v2`) | 5 passed |

**Важно:** каждый режим прогонялся на БД, собранной заново, по одному разу.
Повторный прогон на той же БД ломает `test_outbox_partitions_exist` и
`test_ensure_partitions_*` — это состояние среды, а не дефект кода; исправление
тестовой изоляции в `a956fce` это учитывает.

## Открытые вопросы к ревьюеру

1. Граф — предложение, а не выведенное из DDL правило: DDL фиксирует 8 значений
   `deal_stage` и не задаёт рёбер. Owner ратифицировал ограничения
   (`CANCELLED → ARCHIVED` разрешён, `COMPLETED → CANCELLED` запрещён); согласны
   ли вы с трактовкой остальных переходов?
2. `PATCH /status` пишет `updated_by` из доверенного `user_id`; поле `actor` из
   тела запроса удалено или не используется — достаточно ли этого для аудита
   причины смены стадии?
3. Денежный блок дашборда: `available=false` — временная заглушка до подключения
   `accounting.*` (P-2.2 ждёт решения Owner). Достаточно ли этого для ручного
   тестирования остальных блоков?
4. `fn_retire_old_partitions` (canonical bootstrap) снимает все партиции года
   отсечки — свипер не запускать (`blk-outbox-retire-overreach`); календарную
   семантику retention не меняли без решения Owner. Согласны ли вы с тем, что
   это отдельный дефект bootstrap, а миграция 092 принята в своём объёме?

## Ограничения этой проверки

- Независимый verdict по `a956fce` получен и зарегистрирован
  (`ev-p1-0-p45-independent-verdict-a956fce-20261201`); после него менялись
  только документация, доска и Project Memory.
- Вёрстка проверялась в браузере на 390 и 1440 px (0 обрезанного текста, без
  overflow) на `co6_maint_v2` с `seed_dev.py`; повторно в этом прогоне не
  проверялась.
- `fn_retire_old_partitions` не запускалась: DDL freeze, `blk-outbox-retire-overreach`.
- Production readiness — NOT VERIFIED; Accounting HTTP API — за feature flag.
