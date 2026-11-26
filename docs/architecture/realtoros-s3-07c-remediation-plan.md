# S3-07C — Remediation Plan (секция D — Observability)

> **Статус**: S3-07C **BLOCKED** — 2026-08-15
> **Направление gate**: D. Metrics / alerts (`docs/architecture/realtoros-s3-07-enablement-gate.md` §3.D)
> **Режим**: **DOCS-ONLY** — данный документ является «разбором конкретного remediation» и НЕ вносит изменений
> в код, конфиги, флаги, creds, policy, схему БД, gate-файл. Все изменения кода, описанные ниже, —
> **ТОЛЬКО после явного OK пользователя** и исполняются отдельными пакетами (P1–P4).
> **База фактов**: результаты аудита S3-07C от 2026-08-15 (факты зафиксированы, повторно не перепроверялись).
> **Связанные артефакты**: `realtoros-s3-07-enablement-gate.md` (определение gate A–H, условия C1–C4),
> `realtoros-s3-07c2-retry-spec.md` (закрытие C2, gap-таблица G-0..G-5).
> **Проверено против**: `backend/infrastructure/storage/{s3.py,local.py,service.py}`,
> `backend/api/routes/documents.py`, `backend/services/automation/observability.py`,
> `backend/core/logging/config.py`, `backend/core/middleware/request_context.py`, `backend/main.py`,
> `backend/health.py` (экспортёр), `backend/tests/integration/test_s3_06_e2e_failure.py`,
> живой инстанс `http://127.0.0.1:8090` (systemd `realtoros-api`, uptime 3 дня), MinIO `127.0.0.1:9000`.

---

## 1. Статус и вердикт

- Этап: **S3-07C** (направление D gate S3-07 — metrics/alerts, observability).
- Вердикт аудита: **BLOCKED** — 5 пунктов FAIL (D1, D3, D4, D5, D8), 1 PARTIAL (D6).
- Действующие флаги (S3-07A, не перепроверялись): `(local, 0, 1)` — `STORAGE_BACKEND=local`,
  `STORAGE_S3_WRITES_ENABLED=False`, `STORAGE_LEGACY_READ_FALLBACK_ENABLED=True`. S3 writes в production НЕ включены.
- **BLOCKED означает**: направление D не может получить PASS, пока не выполнены (хотя бы частично) пакеты
  P1+P2 (обязательны для gate D) и P3 (обязателен до enablement — FD-04 MANDATORY). P4 (алерты) —
  docs-only, закрывает D8, блокером enablement не является, но входит в критерий D.
- Сводная таблица пунктов секции D:

| Пункт | Что проверялось | Статус | Закрывается пакетом |
|---|---|---|---|
| D1 | Storage-метрики в production | ❌ **FAIL** | P1 |
| D2 | Label-гигиена (org/user id в labels запрещены) | ✅ **PASS** | — (инвариант для P1/P3) |
| D3 | Счётчики ошибок UploadFailed/StorageUnavailable/IntegrityError/ObjectNotFound | ❌ **FAIL** | P1 |
| D4 | Reconciler FD-04 → orphan-метрики | ❌ **FAIL** | P3 |
| D5 | Probe-метрики (success/failure) | ❌ **FAIL** | P1 |
| D6 | Логирование (contextvars, structural storage-логи, JSON) | ⚠️ **PARTIAL** | P2 |
| D7 | `/metrics` жив, экспорт работает | ✅ **PASS (частично)** — endpoint жив, но `storage_* = 0` | P1 (подключение источника) |
| D8 | Alert-правила | ❌ **FAIL** | P4 (docs-only) |
| D9 | `/health`, `/health/ready`, журнал за 24 ч | ✅ **PASS** | — |

---

## 2. Сводка FAIL/PARTIAL с evidence

### D1 — FAIL: storage-метрик в production НЕТ (0)

- Production-код `backend/infrastructure/storage/` (`s3.py`, `local.py`, `service.py`) —
  **0 совпадений** `logger|metrics|increment|record` (grep пуст).
- S3-ветка upload-пути `backend/api/routes/documents.py:146-194` — без метрик и логов
  (`except Exception: raise` на `documents.py:168-170`); `ocr_step.py` — 0.
- Единственная эталонная семантика имён — **тест-онли** `backend/tests/integration/test_s3_06_e2e_failure.py`
  через in-memory `AutomationMetrics()`:
  - counters: `storage_put_total` (стр. 173), `storage_db_write_total` (209), `storage_resolve_total` (230),
    `storage_get_total` (240), `storage_ocr_read_total` (275), `storage_pipeline_complete_total` (286),
    `storage_read_failure_total` (367), `storage_unavailable_total` (368), `storage_checksum_mismatch_total` (436),
    `storage_orphan_created_total` (493), `storage_orphan_cleanup_total` (501);
  - durations: `storage_put_latency_seconds`, `storage_get_latency_seconds`, `storage_db_write_latency_seconds`,
    `storage_resolve_latency_seconds`, `storage_ocr_read_latency_seconds`, `storage_read_failure_latency_seconds`,
    `storage_orphan_cleanup_latency_seconds`;
  - gauges (тестовые): `storage_pending_operations`, `storage_backlog_age_seconds` (545-546).
- Живой `/metrics` (`http://127.0.0.1:8090/metrics`): экспортируются только 10 automation-семейств,
  **`storage_*` = 0**.

### D3 — FAIL: счётчиков ошибок нет

- Классификация ошибок есть как иерархия `StorageError` (`backend/application/storage/errors.py`, S3-01),
  но в production ни один catch-узел не инкрементирует счётчик.
- Тест-онли: `storage_unavailable_total`, `storage_read_failure_total`, `storage_checksum_mismatch_total`;
  `upload_failed_total` / `object_not_found_total` **отсутствуют даже в тестах**.
- Точки перевода `botocore → StorageError`: `backend/infrastructure/storage/s3.py:302-327` (`_translate_error`).

### D4 — FAIL: reconciler (FD-04) НЕ реализован

- `storage_orphan_*` существует только в тесте (493/501) — production-метрик orphan невозможны,
  т.к. сам reconciler отсутствует.
- `reconciliation_total=9027` на живом `/metrics` — это automation scheduler (S5b), **НЕ storage**.
- Следствие (зафиксировано в `realtoros-s3-07c2-retry-spec.md` §2.2/§3.3): recovery-контур пары S3+DB
  (FD-03: DB fail после PUT ⇒ orphan candidate) в production отсутствует; направления E/G gate
  заблокированы отсутствием reconciler + cleanup worker (FD-11).

### D5 — FAIL: probe-метрик нет

- `probe_storage()` — `backend/infrastructure/storage/service.py:108-188` — без метрик.
- Log-события есть: `application_starting` (`main.py:70`), `storage_probe_ok` (`main.py:91-95`),
  `storage_startup_probe_failed` (`main.py:98`). Метрик success/failure — нет.

### D6 — PARTIAL: логирование частично готово, но request_id не пробрасывается

- structlog настроен (`backend/core/logging/config.py:29-63`): production → JSON, development → pretty;
  `merge_contextvars` в цепочке.
- `RequestContextMiddleware` логирует `request_completed` с `request_id=...` / `correlation_id=...`
  (`backend/core/middleware/request_context.py:61-69`).
- **НО**: `bind_contextvars()` нигде не вызывается (grep → 1 совпадение — только `merge_contextvars`
  в конфиге) ⇒ `request_id` **не пробрасывается** в нижележащие слои.
- Storage-операции не логируются вообще (см. D1).
- Секреты: логируется только path; DSN-пароль редиактится (`main.py:651`, `dsn.replace(...***...)`);
  `config.py:160` `log_safe` для SMTP. Утечек секретов не обнаружено.
- Живой инстанс пишет **pretty-консоль** (`APP_DEBUG → development`), не JSON.

### D8 — FAIL: alert-правил нет нигде

- Нет rule-файлов, нет Alertmanager/Grafana-конфигов, нет сервисов prometheus/grafana/alertmanager на хосте.
- Совпадения «alert» в коде — доменные (`analytics_alert`, SLA `generate_alerts()`), к observability storage не относятся.

### Что уже PASS (не перепроверять)

- **D2 PASS**: `AutomationMetrics.increment` — без label-измерений, org/work ids запрещены
  (`services/automation/observability.py:108`); экспортёр GAP4b без labels, forbidden-token list
  (`health.py:122-125`, `metrics_export.py`). Живой `/metrics`: 0 label-наборов. **Это инвариант
  для P1/P3: любые новые метрики — без labels.**
- **D7 PASS (частично)**: `/metrics` жив (HTTP 200, `text/plain; version=0.0.4`,
  `PrometheusAutomationExporter`, `health.py:111-137`, `main.py:594-628`), но экспортируются только
  10 automation-семейств (`leadership_acquired_total`, `notification_delivery_leadership_acquired_total`,
  `reconciliation_total=9027`, `automation_consumer_routing_mode_*` (3 gauge), `db_connection_state`,
  `notification_delivery_leader`, `registered_jobs`, `scheduler_leader`); `storage_*` = 0.
  Без Prometheus наблюдаемость обеспечивают: structlog-логи, `AutomationMetrics.snapshot()`
  (`services/automation/observability.py:157-166`), `/health/metrics`, `/health/automation`,
  `/health/ready` (200 DB connected).
- **D9 PASS**: `/health` 200; `/health/ready` 200 `database connected`; `/metrics` 200 (10 automation,
  0 storage, 0 labels); `journalctl -u realtoros-api` за 24 ч: 0 error, 0 warning, 0 storage-строк
  (согласуется с writes OFF, local mode, uptime 3 дня). API слушает `:8090` (systemd `realtoros-api`).

---

## 3. Пакеты ремедиации

> Общие правила для всех пакетов:
> - **Код-изменение**: исполняется ТОЛЬКО после явного OK пользователя (см. §5 Scope guard).
> - **Флаги не трогаются**: ни один пакет не переключает `STORAGE_BACKEND` / `STORAGE_S3_WRITES_ENABLED` /
>   `STORAGE_LEGACY_READ_FALLBACK_ENABLED`; состояние `(local,0,1)` сохраняется.
> - **Rollback**: изменения кода откатываются `git revert` (все пакеты аддитивны, без миграций данных);
>   метрики/логи не меняют поведение I/O; reconciler (P3) имеет dry-run и отдельный scheduler-джоб
>   (остановка джоба = остановка сканирования).
> - **Метрики — без labels** (инвариант D2): отдельные имена-счётчики вместо label-измерений.

### P1 — Storage-метрики (закрывает D1, D3, D5)

**Цель**: перенести тестовую эталонную семантику имён S3-06 в production и подключить storage-источник
к живому `/metrics`. Метрики успеха/ошибки по операциям (PUT/GET/DELETE/HEAD), счётчики ошибок
и probe-метрики.

**Объём (файлы/модули)**:
- **Новый модуль**: `backend/infrastructure/storage/metrics.py` — класс `StorageMetrics` по образцу
  `AutomationMetrics` (`backend/services/automation/observability.py:89-166`): counters + durations +
  `snapshot()`; потокобезопасность и отсутствие label-измерений — по образцу `increment`
  (`observability.py:108`).
- **Имена метрик — из тестового набора S3-06** (`test_s3_06_e2e_failure.py`), чтобы тестовая
  эталонная семантика стала production:
  - counters: `storage_put_total`, `storage_get_total`, `storage_db_write_total`, `storage_resolve_total`,
    `storage_ocr_read_total`, `storage_pipeline_complete_total`, `storage_read_failure_total`,
    `storage_unavailable_total`, `storage_checksum_mismatch_total`;
  - durations: `storage_put_latency_seconds`, `storage_get_latency_seconds`,
    `storage_db_write_latency_seconds`, `storage_resolve_latency_seconds`, `storage_ocr_read_latency_seconds`,
    `storage_read_failure_latency_seconds`;
  - тестовые gauge-имена `storage_pending_operations`, `storage_backlog_age_seconds` (545-546)
    в P1 **не переносятся** (семантика — очередь/возраст, относится к reconciler'у P3; вопрос имен
    орфан-семейств — см. P3).
- **Счётчики ошибок** (закрывает D3) в catch-точках перевода `botocore → StorageError`
  (`s3.py:302-327`) и в upload-пути (`documents.py:168-170`):

| Ошибка (иерархия `application/storage/errors.py`) | Счётчик | Статус имени |
|---|---|---|
| `StorageUnavailable` | `storage_unavailable_total` | есть в тестовом наборе (368) |
| `IntegrityError` (checksum mismatch) | `storage_checksum_mismatch_total` (+ `storage_integrity_error_total`) | первое есть в тесте (436), второе — новое |
| `UploadFailed` | `storage_upload_failed_total` | **новое** (в тестах отсутствует) |
| `ObjectNotFound` | `storage_object_not_found_total` | **новое** (в тестах отсутствует) |
| read-path ошибки | `storage_read_failure_total` | есть в тестовом наборе (367) |

  Альтернатива (на выбор пользователя): единый счётчик `storage_errors_total` без label-измерений
  (D2 запрещает labels) — но тогда теряется разбивка по типам; **рекомендация: отдельные имена**.
- **Probe-метрики** (закрывает D5): `storage_probe_success_total` / `storage_probe_failure_total` —
  инкремент вокруг `probe_storage()` (`main.py:91-98`) и внутри `service.py:108-188` (на каждую
  ветку исхода); строго no-op при writes OFF (ветка `service.py:130-133` не трогается — метрика
  просто не инкрементируется).
- **Точки вызова**:
  - `S3StorageAdapter.put/get_to_temp/exists/delete` — `backend/infrastructure/storage/s3.py`
    (put `345-458`, get_to_temp `460-509`, head/exists `329-341, 511-526`, delete `528-546`);
  - upload-путь S3-ветки — `backend/api/routes/documents.py:146-194` (`storage_put_total`,
    `storage_db_write_total` вокруг `repo.save` `documents.py:219-220`, `storage_pipeline_complete_total`);
  - `probe_storage` — `backend/infrastructure/storage/service.py:108-188`, `backend/main.py:91-98`.
- **Подключение в `metric_sources`** (закрывает D7-частично): добавить storage-источник в список
  `main.py:603-613` → `storage_*` появляются на живом `/metrics` рядом с automation-семействами.

**Зависимости**: P1 зависит от существующей инфраструктуры экспорта D7 (`PrometheusAutomationExporter`,
`health.py:111-137`, `main.py:594-628`) — новый источник просто добавляется в `metric_sources`
(без изменений экспортёра). Не зависит от P2/P3; пересечение с решением пользователя по
retryable-признаку (G-3) — см. §6 (б).

**Риски**:
- Нарушение label-гигиены (D2) — митигируется: только отдельные имена, запрет label-измерений
  закрепляется в коде `StorageMetrics`.
- Перекос семантики тест-онли имён при переносе в production — митигируется: тест
  `test_s3_06_e2e_failure.py` остаётся эталоном; при расхождении имён — решение пользователя (§6).
- Стоимость: пренебрежимо мала (in-memory counters, без I/O).

**Rollback**: `git revert` коммита P1; флаги не задействованы; экспортёр и `metric_sources` возвращаются
к исходному списку. Поведение I/O не меняется — откат безопасен в любой момент.

**Operational impact**: на живом `/metrics` появятся `storage_*`-семейства (0 при writes OFF — это
ожидаемо и само по себе диагностично); журнал без изменений (логи — пакет P2).

**Код-изменение**: **ДА** (новый модуль + вызовы в адаптере/upload-пути/probe + `metric_sources`).

**Приоритет**: **обязателен для gate D** (D1/D3/D5/D7-частично). Второй в рекомендованной
последовательности (после P3) — либо первый, если пользователь хочет метрики раньше reconciler'а (§6 (а)).

---

### P2 — Логирование (закрывает D6 PARTIAL)

**Цель**: пробросить `request_id`/`correlation_id` во все нижележащие слои, добавить structural
log-события storage-операций, включить JSON-формат на production.

**Объём (файлы/модули)**:
- **`bind_contextvars`**: в `RequestContextMiddleware` (`backend/core/middleware/request_context.py:61-69`)
  — `bind_contextvars(request_id=..., correlation_id=...)` при входе в обработку запроса и `unbind`
  при завершении (в `finally`, чтобы исключить утечку контекста между async-задачами).
  Сейчас `bind_contextvars()` не вызывается нигде (grep → только `merge_contextvars` в
  `core/logging/config.py:29-63`), поэтому поля из `request_completed` не доходят до нижележащих слоёв.
- **Structural log-события `storage_op`**: в `backend/infrastructure/storage/s3.py` (put/get_to_temp/
  exists/delete) и в upload-пути `documents.py:146-194` — событие с полями
  `operation`, `outcome` (ok/failed/not_found), `duration_ms`, `key_prefix` (**без `document_id` —
  только org-scoped prefix**, напр. `organizations/{org_id}/documents/`; безопасность секретов —
  по образцу `main.py:651` / `config.py:160`).
- **JSON на проде**: проверить `APP_DEBUG` на живом инстансе (сейчас пишется pretty-консоль —
  `APP_DEBUG → development`); при необходимости — явная настройка формата JSON в production-окружении
  (формат уже предусмотрен `config.py:29-63`). Изменение формата — через конфиг окружения,
  не через код; флаги S3 не задействуются.

**Зависимости**: независим от P1/P3 (использует уже существующую structlog-цепочку и middleware);
облегчает разбор алерта RetryExhaustion (P4) и re-audit D6.

**Риски**:
- Утечка contextvars между запросами (async) — митигируется `unbind` в `finally`.
- Попадание чувствительных данных в логи — митигируется: только `key_prefix` (org-scoped),
  запрет `document_id`/контента/секретов; редиакция DSN уже есть (`main.py:651`).
- Смена формата на JSON меняет читаемость `journalctl` — операционный эффект, документируется;
  rollback — вернуть формат (конфиг окружения).

**Rollback**: `git revert` (для middleware/логов) + возврат формата в конфиге окружения; флаги не трогаются.

**Operational impact**: `journalctl -u realtoros-api` начнёт показывать `storage_op`-события
(сейчас 0 storage-строк, D9) и `request_id` во всех слоях; при writes OFF события будут
редкими (local-режим, только probe/read-fallback).

**Код-изменение**: **ДА** (middleware + storage-логи; JSON-формат — конфиг окружения).

**Приоритет**: **обязателен для gate D** (D6). Третий в рекомендованной последовательности.

---

### P3 — Orphan reconciler (закрывает D4; FD-04 MANDATORY)

**Цель**: реализовать reconciliation orphan-объектов (FD-04, обязателен до enablement — направления
E/G gate заблокированы его отсутствием) и метрики orphan. Закрывает D4 и даёт данные для алерта
OrphanCandidatesGrowing (P4).

**Объём (файлы/модули)**:
- **`list`-операция в порт**: `ObjectStoragePort` сейчас содержит только
  `put/get_to_temp/exists/delete` — **list НЕТ** (см. `realtoros-s3-07c2-retry-spec.md` §2.2,
  gap G-1/E). Добавить `list(prefix)` в протокол + реализацию:
  - `S3StorageAdapter.list` — prefix-scan `ListObjectsV2` по `organizations/{org_id}/documents/...`
    (пагинация, 1000 ключей/страница; учесть `x-amz-meta-*`);
  - `LocalStorageAdapter.list` — сканирование FS по префиксу (паритет порта).
- **Reconciler-джоб** (новый модуль, напр. `backend/infrastructure/storage/reconciler.py`):
  - алгоритм: prefix-scan `organizations/{org_id}/documents/{doc_id}/original` → возраст объекта
    (mtime/LastModified) > grace window → нет DB-записи (cross-check по split-колонкам
    `storage_provider|storage_bucket|storage_key`) → **mark** → **delete после policy threshold**
    (FD-03: DB fail после PUT ⇒ orphan candidate; out-of-band, НЕ in-request rollback);
  - **dry-run режим** (default ON в первом релизе): только mark + метрики, без физического удаления;
  - MinIO metadata: `x-amz-meta-document-id` / `organization-id` / `checksum-sha256` —
    проверять/проставлять при записи (PUT-путь `s3.py`) и использовать при cross-check;
  - **scheduler/worker**: отдельный джоб (по образцу automation scheduler S5b, НЕ в request path);
  - тесты: unit (mocked list/delete, grace/threshold, dry-run) + E2E db-failure (расширение
    `test_s3_06_e2e_failure.py`).
- **Метрики** (в `StorageMetrics` из P1):
  - counters: `storage_orphan_candidates_total`, `storage_orphans_deleted_total`,
    `storage_orphan_reconcile_errors_total`;
  - gauge: `storage_orphan_candidates_pending`;
  - ⚠️ консолидация имён: в тестовом наборе S3-06 уже есть `storage_orphan_created_total` (493) /
    `storage_orphan_cleanup_total` (501) — при реализации P3 имена семейств согласовать с тестом
    (решение пользователя, §6 (е) — см. NOT VERIFIED/оговорки).

**Зависимости**:
- **P1** (метрики) желателен до/вместе с P3 — orphan-счётчики живут в `StorageMetrics`; порядок
  P3→P1 допустим (метрики добавляются тем же PR).
- **Пересечение с 07D**: P3 — это направления **E (Reconciliation semantics)** и **G (Orphan policy, FD-11)**
  gate S3-07; после реализации P3 направления E/G подлежат re-audit (см. §4). Grace/threshold/policy
  delete должны быть согласованы с FD-11 (delete = logical only для документов; физическое удаление
  orphan-объектов БЕЗ DB-записи — предмет reconciler'а, но порог/retention — решение пользователя).
- **Retry-спека (07C2)**: P3 закрывает gap G-2 (app-level recovery пары S3+DB отсутствует —
  «reconciler обязателен до enablement»).

**Риски**:
- Ложные срабатывания (удаление валидного объекта) — митигируется: grace window + cross-check с БД
  + **dry-run по умолчанию** + mark-фаза до delete.
- Нагрузка на MinIO при полном prefix-scan — митигируется: пагинация, окно сканирования,
  ограничение страниц за проход.
- Несогласованность имён метрик с тестовым набором — митигируется решением пользователя (§6).
- Физическое удаление — только после policy threshold и явного включения non-dry-run (решение
  пользователя; в рамках данного плана ничего не удаляется).

**Rollback**: остановка scheduler-джоба (сканирование прекращается); `git revert` кода;
физические удаления в dry-run не происходят. Флаги не трогаются.

**Operational impact**: при writes OFF reconciler фактически не находит кандидатов (local-режим,
новые S3-строки не создаются) — метрики на нуле, что корректно; джоб становится значимым
только после перехода `(s3,1,1)` (Enablement Plan).

**Код-изменение**: **ДА** (порт + адаптеры + джоб + метрики + тесты).

**Приоритет**: **обязателен до enablement** (FD-04 MANDATORY; E/G заблокированы). Первый в
рекомендованной последовательности (или второй — по решению пользователя, §6 (а)).

---

### P4 — Alert-определения (закрывает D8; docs-only, БЕЗ provisioning)

**Цель**: зафиксировать набор alert-правил как документ, чтобы D8 имел закрытие; инфраструктура
алертинга (Prometheus/Alertmanager) НЕ разворачивается в рамках этого плана.

**Объём**: новый документ (напр. `docs/architecture/realtoros-s3-07c-alerts.md`) + раздел в этом
плане — 5 алертов с триггером/окном/severity/действием:

| Alert | Условие | Окно | Severity | Источник данных |
|---|---|---|---|---|
| **StorageErrorsHigh** | рост `storage_upload_failed_total` / `storage_unavailable_total` > порога; при writes ON — >0 | 5–10 мин | warning/critical | P1 (счётчики) |
| **StorageProbeFailed** | `storage_probe_failure_total` > 0 за окно старта ИЛИ log `storage_startup_probe_failed` | стартовое окно | critical | P1 (probe-метрики) + существующий лог (`main.py:98`) |
| **OrphanCandidatesGrowing** | `storage_orphan_candidates_pending` > порога | 10–30 мин | warning | P3 (gauge) |
| **RetryExhaustion** | log-событие re-raise после `max_attempts=3` / `UploadFailed`; после внедрения D3 — рост счётчика | 5 мин | warning | P2 (логи) + P1 (счётчики) |
| **MetricsScrapeEmpty** | `/metrics` 200, но 0 storage-семейств при writes ON | 15 мин | warning | D7 (живой `/metrics`) |

**Зависимости**: P1 (счётчики/probe), P3 (orphan gauge), P2 (RetryExhaustion log). Без P1/P3/P2
алерты не имеют источников данных — P4 исполняется последним.

**Риски**: «бумажные» алерты без рантайма не срабатывают и могут устареть — митигируется:
определения синхронизированы с реальными именами метрик P1/P3 (пере-аудит после внедрения);
provisioning — отдельное решение пользователя (§6 (в)).

**Rollback**: документ удаляется/пересматривается; рантайм-изменений нет.

**Operational impact**: нет (docs-only). При принятии решения о provisioning (§6 (в)) —
отдельный инфраструктурный пакет вне данного плана.

**Код-изменение**: **НЕТ** (docs-only).

**Приоритет**: закрывает D8; не блокирует enablement, но входит в критерий D. Четвёртый в
рекомендованной последовательности.

---

## 4. Порядок исполнения и пере-аудит

**Рекомендация**: **P3 → P1 → P2 → P4** (или по решению пользователя, §6 (а)).

Обоснование: P3 — единственный обязательный-до-enablement пакет и самый рискованный (физические
удаления, пусть и за dry-run); P1 даёт метрики, на которые опираются P3 (счётчики живут в одном
модуле) и P4; P2 улучшает наблюдаемость ретраев для P4; P4 замыкает D8 последним, когда все
источники данных существуют. Альтернатива P1→P3→P2→P4: если пользователь хочет видеть `storage_*`
на `/metrics` раньше, чем начнётся работа над reconciler'ом.

| Шаг | Пакет | Закрывает | Пере-аудит после шага |
|---|---|---|---|
| 1 | P3 (reconciler) | D4, направления E/G | **07D re-audit**: E (Reconciliation semantics, FD-03/FD-04) + G (Orphan policy, FD-11): dry-run, grace/threshold, metadata, метрики orphan, list-операция в порту |
| 2 | P1 (метрики) | D1, D3, D5, D7-частично | **07C re-audit**: D1 (storage_* на живом /metrics), D3 (счётчики ошибок), D5 (probe-метрики), D2 (label-гигиена новых семейств), D7 (storage-семейства в экспорте) |
| 3 | P2 (логирование) | D6 | **07C re-audit**: D6 (request_id в нижележащих слоях, storage_op-события, JSON на проде); совместно с P1 — полный re-audit направления D |
| 4 | P4 (алерты) | D8 | **07C re-audit**: D8 (набор из 5 алертов, синхронизация имён с P1/P3); итоговый вердикт направления D → PASS/остаточные гэпы |

После шагов 1–4: повторный прогон чеклиста D (`gate §3.D`), фиксация вердикта в аудит-логе,
после чего направление D может быть закрыто; общий GO по-прежнему зависит от остальных направлений
(A/B/C/E/F/G/H) и условий C1–C4.

---

## 5. Scope guard

Данный REMEDIATION-ПЛАН **НЕ включает** (и не исполняет):

- **любые переключения production-флагов**: `STORAGE_BACKEND`, `STORAGE_S3_WRITES_ENABLED`,
  `STORAGE_LEGACY_READ_FALLBACK_ENABLED` остаются `(local, 0, 1)`; переходы rollout-последовательности
  — только в отдельном Enablement Plan после полного GO;
- **изменения кода** (P1–P3) — **ТОЛЬКО после явного OK пользователя**; до OK пакеты существуют
  как спецификация в §3;
- изменения creds/policy MinIO, схемы БД, миграций, systemd-юнитов; рестарты сервисов;
- **изменение gate-файла** `realtoros-s3-07-enablement-gate.md` (данный документ — отдельный артефакт);
- **Production Enablement Plan** — остаётся отдельным документом, выпускается только после полного GO
  (0 FAIL по всем обязательным направлениям и C1–C4 CLOSED);
- развёртывание Prometheus/Alertmanager/Grafana (provisioning — предмет решения пользователя, §6 (в),
  и отдельного инфраструктурного пакета).

Всё, что выходит за рамки пакетов P1–P4 (например, HTTP-идемпотентность G-4, retryable-признак G-3,
прочие gaps 07B), фиксируется как findings и передаётся в Enablement Plan либо в отдельные пакеты
по решению пользователя (§6).

---

## 6. Решения, требующие пользователя

| # | Решение | Варианты | Влияние |
|---|---|---|---|
| (а) | **Какой пакет исполнять первым** | P3→P1→P2→P4 (рекомендация) или P1→P3→P2→P4 | Определяет, что появляется раньше: reconciler (разблокирует E/G) или storage-метрики на живом /metrics |
| (б) | **Retryable-признак (G-3 из 07B)** — включить в P1 или отдельным пакетом | В P1 (классификация `StorageUnavailable=retryable` / `UploadFailed`/`IntegrityError`=нет кодифицируется вместе с счётчиками ошибок) или отдельно | Влияет на состав P1 и на алерт RetryExhaustion (P4) |
| (в) | **Alerts provisioning** — принять docs-only (P4 как есть) или ставить Prometheus/Alertmanager | docs-only (рекомендация для текущего этапа; алерты не срабатывают до provisioning) или инфраструктурный пакет | Закрытие D8 в полном смысле (правила исполняются) требует рантайма; docs-only закрывает формально |
| (г) | **HTTP-идемпотентность (G-4 из 07B)** — включить или scope-out | Включить отдельным пакетом (`Idempotency-Key`/dedup на upload) или явный scope-out «допускаются дубликаты при клиентских ретраях» | Вне D-направления, но влияет на полноту Enablement; scope-out фиксируется явным решением |
| (д) | **Имена орфан-метрик** — консолидация тестового набора (`storage_orphan_created_total`/`storage_orphan_cleanup_total`, 493/501) с набором P3 (`storage_orphan_candidates_total`/`storage_orphans_deleted_total`/…) | Переименовать тест под P3, расширить P3 под тест, или допустить оба семейства | Единая эталонная семантика имён (инвариант «тест = production») |
| (е) | **Grace/threshold/policy для P3** (retention до физического удаления orphan, non-dry-run включение) | Значения grace/threshold; когда разрешить delete-фазу | Безопасность reconciler'а; согласование с FD-11 |

---

## 7. NOT VERIFIED / оговорки

- Все факты аудита взяты из результата 07C от 2026-08-15 и в рамках данного документа **не перепроверялись**
  (задание: «факты, не перепроверяй»).
- Эффективность алертов P4 без рантайма (Prometheus/Alertmanager) — NOT VERIFIED по определению
  (docs-only, §6 (в)).
- Фактическое поведение reconciler'а (P3) против реального MinIO (скорость prefix-scan, нагрузка,
  поведение пагинации) — NOT VERIFIED; проверяется тестами после реализации (unit + E2E db-failure).
- Точный состав `metric_sources` (`main.py:603-613`) и порядок экспорта после добавления
  storage-источника — подлежит проверке при исполнении P1 (в рамках плана только спецификация).
- Значение `APP_DEBUG` на живом инстансе и факт переключения формата логов на JSON — подлежит
  проверке при исполнении P2 (в рамках плана зафиксирован факт pretty-консоли из аудита).

---

*Конец документа. Следующий шаг: решение пользователя по §6, затем исполнение выбранного пакета
(код — только после явного OK). После P1+P2 — re-audit 07C; после P3 — re-audit 07D (E/G).*
