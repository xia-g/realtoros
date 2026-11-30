# P0.6-F Correction Work Order (2026-11-30)

Статус-контекст: `P0.6-G = VERIFIED`, `P0.6-F = FAIL / BLOCKED`, `blk-p06f-ir-01-login-tid = OPEN / CRITICAL`,
DDL / RLS freeze = ACTIVE, `P1 Accounting = INACTIVE`.
Разрешение Owner: **AUTHORIZED** — подготовка и выполнение correction work item строго по пяти пунктам
§7.1 отчёта `P0_6_F_INDEPENDENT_REVIEW_REPORT.md`.

> ВНИМАНИЕ: сам файл `P0_6_F_INDEPENDENT_REVIEW_REPORT.md` в репозитории отсутствует (не закоммичен).
> Настоящий work order составлен по таблице решений Owner (IR-01…IR-12) из решения от 2026-11-30.
> Перед стартом работ его пункты нужно сверить с дословным §7.1 и приложить отчёт в репозиторий
> отдельным коммитом документации.

## Ограничения (соблюдаются безусловно)

1. Scope = пять пунктов §7.1, ничего сверх.
2. Canonical DDL (`backend/migrations/ddl/canonical_schema_bootstrap.sql`) не меняется.
3. RLS-политики не меняются без отдельного решения Owner.
4. Никаких новых ролей и permissions-таблиц.
5. Tenant isolation и audit immutability не ослабляются.
6. Существующие незакоммиченные изменения сохраняются.
7. Без commit / push / reset / переписывания истории без отдельного разрешения.

## Work items (черновик регистрации, ключи зарезервированы)

### CO-1 — IR-01 / blk-p06f-ir-01-login-tid (P0, CRITICAL)
Реальный login path выдаёт tid. Приоритет: P0 blocker.
- `POST /api/v1/auth/login` (реальный путь фронтенда) после аутентификации и выбора активной
  организации возвращает tid из доверенного серверного контекста: активная организация
  (`app.organizations.tenant_id`) выбранного membership, не клиентский claim.
- Никакого ручного изготовления JWT в acceptance-сценарии.
- Acceptance: реальный login → выбор организации → tid → успешные `GET /clients`,
  `GET /properties`, `GET /deals` тем же cookie-сеансом (воспроизводимая команда в CO-6).

### CO-2 — IR-07 (P0)
Серверный cross-check tid ↔ tenant выбранного membership на каждом запросе.
- tid запроса обязан совпадать с `tenant_id` организации активного membership пользователя;
  несовпадение → 403 (fail-closed). JWT-claims не авторизуют сами по себе.
- Acceptance-критерий 2: запрос с tid, не соответствующим tenant выбранного membership, → 403,
  без утечки данных.

### CO-3 — IR-05 (P0)
Серверные tenant-предикаты для list/advance.
- `GET /deals` (list) и `PATCH /deals/{id}/status` (advance) несут tenant-предикат из
  доверенного контекста, как уже сделано для canonical `clients`/`properties` и legacy
  `GET /deals/{id}`.
- Acceptance-критерий 3: cross-tenant list/advance под `realtoros_rls` (NOBYPASSRLS)
  возвращает rowcount 0 / 403/404, чужие данные не читаются и не изменяются.

### CO-4 — IR-06 (P0)
Устранить WORKER bypass в outbox.
- Путь обработки outbox-воркером обязан нести корректный tenant-контекст события; возможность
  межтенантного чтения/записи через worker-соединение устранена (fail-closed при отсутствии
  tenant-контекста), права publisher не повышаются.
- Проверяется вместе с существующими `claim_batch` / `mark_failed` тестами
  (`tests/integration/database/test_outbox_publisher.py`).

### CO-5 — IR-03 + IR-04 + IR-08…IR-12 (Major/Minors)
- **IR-03 (schema drift):** установить причину расхождения live DB с canonical DDL
  (bootstrap vs накопленные миграции), задокументировать; допустимое отклонение — только с
  объяснением (acceptance-критерий 4). DDL не меняется.
- **IR-04 (soft-delete test vs DDL):** исправить контракт теста под canonical DDL
  (`app.*` без soft-delete колонок в затронутой таблице); DDL под тест не подгоняется.
- **IR-08…IR-12:** исправления строго в рамках §7.1; каждый с тестом, воспроизводящим дефект.

### CO-6 — IR-02 (процессуальное, сквозное)
Воспроизводимость: фиксированная среда + одна команда acceptance для каждого пункта, без
ручных JWT. Формат (проверенные ранее команды, режимы 1 и 2 RLS-приёмки):

```
# MODE 1 (привилегированный setup-DSN + проверки под realtoros_rls)
DATABASE_URL="postgresql+asyncpg://realtoros:realtoros@127.0.0.1:5432/realtoros" \
REALTOROS_RLS_DSN="postgresql://realtoros_rls:$PW@127.0.0.1:5432/realtoros" \
SECRET_KEY=devsecret AI_CHATGPT_API_KEY=x PYTHONPATH=$PWD/backend:$PWD \
.venv/bin/python3 -m pytest tests/target tests/integration -q
# MODE 2 — полностью непривилегированный: оба DSN = realtoros_rls
```

## Повторная приёмка (после реализации)
1. Реальный login → организация → tid → Clients/Properties/Deals.
2. Несовпадение tid и tenant membership → отказ.
3. Tenant isolation list/advance/outbox.
4. Live DB ↔ canonical DDL: согласовано или задокументированное допустимое отклонение.
5. Воспроизводимый acceptance без ручного JWT.
6. Независимый повторный review Antigravity по всем шести вопросам — только PASS открывает
   закрытие P0.6-F и рассмотрение P1 Accounting.

## Отдельное поручение: disclosure о прямой редактуре Project Memory (C1)

Проверено 2026-11-30, история сохранена:
- Снапшоты `docs/project_memory/*.bak-pre-r1` существуют и закоммичены (`1ca792b`,
  «feat(p0-6): finalize M4/M5 acceptance, restore browser E2E design C1 hybrid persistence»).
- Diff `VERIFICATION_EVIDENCE.json` vs `.bak-pre-r1`: **0 удалённых** evidence-записей, только
  добавления (AR1-EV-*, ev-0xx, ev-p0-6-* и др.) — задних переписываний свидетельств нет.
- Прежняя прямая редактура (создание `.bak-pre-r1` вручную) фиксируется как отклонение от
  процесса; старые свидетельства задним числом не переписываются.
- Дальнейшая регистрация (включая items CO-1…CO-6 выше и статус `blk-p06f-ir-01-login-tid`)
  — только через штатный MCP Project Memory (actor hermes), не прямой правкой JSON.

## Перед стартом — нужно от Owner
- Приложить / закоммитить `P0_6_F_INDEPENDENT_REVIEW_REPORT.md` и подтвердить дословные пять
  пунктов §7.1 (файла нет в репо; группировка CO-5 объединяет IR-03/04/08–12 по таблице решений).
