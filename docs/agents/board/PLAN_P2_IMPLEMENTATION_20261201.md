# План реализации P-2 — accounting, настройки и разблокировка

**Цикл:** P1.0/P1.1 · **Дата:** 2026-12-01 · **Автор:** R1 (архитектор) + R3
**Основание:** решения Owner 1–12 (`OWNER_DECISIONS_20261201_BLOCKERS.md`), ADR-058, ADR-059, work order `WORK_ORDER_P2.0.md`.
**Статус:** план принят к исполнению; этапы, требующие решения Owner, помечены `GATE-OWNER`.

## 1. Что уже закрыто

| # | Пункт | Доказательство |
|---|-------|----------------|
| D-1 | P-2.1 инвентаризация accounting (13 216 строк, 60 маршрутов, 9 таблиц `accounting`) | `WORK_ORDER_P2.0.md` §2 |
| D-2 | P-2.2 ADR-058 APPROVED + ADR-059 (организация = юрлицо) | `docs/adr/ADR-058-*.md`, `ADR-059` |
| D-3 | Решения Owner 1–11 записаны в память и блокеры | `OWNER_DECISIONS_20261201_BLOCKERS.md` |
| D-4 | Настройки и сроки хранения вынесены в таблицу `public.system_settings` | `093_settings_registry.sql`, `backend/core/settings/`, 17 тестов |

## 2. План по пунктам

### P-2.3 — Реестр настроек и сроков хранения (текущий цикл) — `DONE (ITEM-DONE)`

- Реестр 25 ключей (`retention.*`, `sla.*`, `limits.*`, `security.*`, `accounting.*`, `regional.*`, `branding.*`, `domain.*`), типы/диапазоны/tenant-override.
- Хранилище: `public.system_settings` (глобально) + `tenant_configurations.settings` (организация), кэш 60 с.
- API: `GET/PUT /api/v1/platform/settings`, `/registry`, `/domains`; чтение admin/manager, запись admin.
- Подключено: dedup-свипер, CLI реконсилера хранилища.
- Приёмка: чистая БД bootstrap + 093, 17 passed; targeted unit 125 passed.
- **Остаток:** audit/documents/session retention подключаются в P-2.4 после L-006.

### P-2.4 — Досведение retention в код — `TODO`

- Подключить `retention.audit_log_days` (очистка audit), `retention.document_years` (политика удаления документов), `security.session_ttl_hours` (сессии).
- Значения по умолчанию технические; юридические сроки — только после ответа юриста (L-006, `GATE-OWNER`).
- Критерий: ни одного литерала срока хранения вне реестра; тест на каждое подключение; отчёт `docs/agents/board/VERIFY_P2_4.md`.

### P-2.5 — Скрипт проверки автоматизации (решение Owner 11) — `DONE (ITEM-DONE)`

- `backend/scripts/run_automation_check.py`: запускает то, что запускала бы автоматизация — outbox-свипер, dedup-очистку, `fn_ensure_partitions`, dry-run реконсилера, обработчик accounting-событий.
- Флаги автоматизации остаются OFF; скрипт — только ручной запуск на dev/staging, всё берёт из settings.
- Критерий: запуск на чистой canonical БД без ручных SQL; отчёт о каждом шаге; ненулевой exit при ошибке.

### P-2.6 — Accounting HTTP за флагом (work order §3, решение B) — `TODO`

- `ACCOUNTING_HTTP_API_ENABLED` default OFF; при OFF шесть роутеров не монтируются и путей нет в OpenAPI.
- Прямые SELECT из accounting в CRM-таблицы не добавляются.
- Критерий: тест «флаг OFF → нет путей в OpenAPI, нет запросов к `accounting`»; флаг ON → 200/403 управляемо, не 500.

### P-2.7 — Domain/DDL alignment accounting (P-2.4 work order) — `TODO`, не меняет DDL

- Отчёт расхождений `backend/accounting` ↔ canonical D9 с path:line, без правок DDL.
- Критерий: каждая из 33 отсутствующих таблиц `accounting.*` имеет строку «нужна / не нужна / переименовать».

### P-2.8 — Генератор сид-данных (решения 7–8) — `TODO`

- Правдоподобные случайные данные (~50 сделок, ~100 клиентов, 6 месяцев платежей, негативные кейсы, чужой tenant) для демо и staging.
- Критерий: детерминированный seed; повторный запуск идемпотентен; чужой tenant не виден в API.

### P-2.9 — Staging в DSN guard (решение 9) — `TODO`

- Точечная правка allowlist + запись в `DEPLOY_MIGRATE.md`.
- Критерий: staging-DSN проходит guard, production-хосты без явного разрешения — нет.

### P-2.10 — Миграция отсечки партиций outbox (решение 4) — `TODO`

- Исправление `fn_retire_old_partitions` (сравнение `YYYYmMM`, удаление без архива). DDL freeze снят точечно для этой миграции.
- Не путать с DEF-P06F-OUTBOX-MAINT-001 (журнал обслуживания) — он остаётся отдельным блокером.
- Критерий: тест на чистой БД, старые месячные партиции удаляются, текущая не затрагивается.

### P-2.11 — Финансовая архитектура ADR-056 — `GATE-OWNER`

- Нужен вариант 1/2/3 и ответы Q1–Q5. Без этого запрещены DDL и финансовые контракты (блокер `blk-p1-financial-ddl-freeze`).
- После решения: P-2.12 precision/scale, P-2.13 периоды/балансы, P-2.14 сверка.

## 3. Порядок исполнения

1. P-2.3 (закрыт) → 2. P-2.5 (скрипт) → 3. P-2.4 (retention в код) → 4. P-2.6 (флаг) → 5. P-2.8/P-2.9 → 6. P-2.7 → 7. P-2.10 → 8. P-2.11+ (после Owner).

Правило: этап считается закрытым только при `VERIFIED` — собственный прогон + независимый verdict (R4), запись в Project Memory.

## 4. Что не делается без Owner

- Любой DDL вне точечно разрешённых миграций 092/093/P-2.10.
- Включение feature flags автоматизации.
- Изменения финансовой модели (ADR-056), precision/scale.
- Push/merge; production-действия; юридические сроки хранения до L-006.
