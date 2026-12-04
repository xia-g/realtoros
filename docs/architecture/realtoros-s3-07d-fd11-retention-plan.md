# S3-07D — Remediation Plan (секция G — FD-11 retention контур)

> **Historical record.** Любой `alembic upgrade head` ниже — исторический контекст, не поддерживаемый шаг установки; см. `backend/migrations/README`.

> **Статус**: S3-07D **BLOCKED** — 2026-08-15 (по букве секции G; write-path S3-07 НЕ блокируется, см. §1)
> **Направление gate**: G. Orphan policy (FD-11) — `docs/architecture/realtoros-s3-07-enablement-gate.md` §3.G
> **Режим**: **DOCS-ONLY** — данный документ является «разбором конкретного remediation» и НЕ вносит изменений
> в код, конфиги, флаги, creds, policy, схему БД, миграции, gate-файл. Все изменения кода, описанные ниже, —
> **ТОЛЬКО после явного OK пользователя** и исполняются отдельными пакетами (F1–F6).
> **База фактов**: результаты re-audit S3-07D от 2026-08-15 (факты зафиксированы, повторно не перепроверялись).
> **Связанные артефакты**: `realtoros-s3-07-enablement-gate.md` (определение gate A–H, FD-11 = §G),
> `realtoros-s3-07c-remediation-plan.md` (P1–P4, секция D; P3 реализован полностью — d4457cb, de33c75, 943ecf5, 168 passed),
> `realtoros-s3-07c2-retry-spec.md` (закрытие C2).
> **Проверено против**: `backend/migrations/versions/058_document_storage_columns.py` (образец аддитивной миграции),
> `backend/migrations/versions/048_create_document_intake_table.py` (DDL `document_intake` — `status TEXT` без CHECK-constraint),
> `backend/services/document_lifecycle.py` (Document, `transition_document`, `DocumentRepository`),
> `backend/application/storage/port.py` (контракт `ObjectStoragePort.delete`, docstring FD-11, стр. 70–79),
> `backend/infrastructure/storage/s3.py` (`S3StorageAdapter.delete`, стр. 546–565; `_translate_error`, стр. 302–327),
> `backend/infrastructure/storage/reconciler.py` (OrphanReconciler FD-04/P3b, `OrphanMetrics`, CLI — образец runtime),
> `backend/infrastructure/storage/service.py` (probe, вызов delete на стр. 177 — sentinel).

---

## 1. Статус и вердикт

- Этап: **S3-07D re-audit** (повторный аудит направлений E и G после реализации P3).
- Вердикт аудита: **BLOCKED по букве секции G** — G2/G3 FAIL; E **8/8 PASS**.
- Действующие флаги (S3-07A, не перепроверялись): `(local, 0, 1)` — S3 writes в production НЕ включены.
- Сводная таблица пунктов секции G:

| Пункт | Что проверялось | Статус | Закрывается |
|---|---|---|---|
| G1 | Delete = logical only; нет DELETE endpoint; `transition_document` меняет только status (`document_lifecycle.py:104-117`); `delete_object` только в примитиве `S3StorageAdapter.delete` (`s3.py:546-565`, docstring «FD-11 retention is a separate concern»); вызовы: `service.py:177` (probe sentinel) и `reconciler.py:763` (dead by config); контракт `port.py:70-79` | ✅ **PASS** | — |
| G2 | `deletion_eligibility_timestamp` в `public.document_intake` | ❌ **FAIL** | **F1** |
| G3 | Cleanup worker (FD-11 retention) | ❌ **FAIL** | **F2+F3** |
| G4 | Разделение lifecycle: reconciler классифицирует orphan ТОЛЬКО при полном отсутствии canonical-строки; ЛЮБАЯ строка в ЛЮБОМ статусе блокирует (SQL `WHERE (storage_provider='s3' AND storage_key=%s) OR document_id=%s LIMIT 1` — без status filter); archived/logically-deleted — зона FD-11 worker'а | ✅ **PASS** | — |
| G5 | Version-aware delete-marker семантика (delete = raw `delete_object` → marker, исторические версии НЕ purge; полный purge — `list_object_versions` + `delete_objects` по `VersionId` — НЕ реализован, FD-11/out-of-scope) | ✅ **PASS** | (full purge = **F3**) |
| G6 | Наблюдение: pre-existing тестовые объекты (см. §7 NOT VERIFIED) | ✅ **PASS (observation)** | оператор/reconciler при enablement |

### G2 — FAIL: `deletion_eligibility_timestamp` отсутствует

- Проверено по `information_schema.columns` для `public.document_intake`: присутствуют
  `storage_provider | storage_bucket | storage_key | storage_version_id | checksum_sha256` — колонки eligibility **нет**.
- Миграция `058_document_storage_columns.py:50-56` добавляет только 5 storage-колонок (FD-01/S3-04).
- `grep deletion_eligibility` — **0 вхождений** в коде (единственное упоминание — docstring `port.py:75`).
- Alembic head = `058_document_storage_columns`.

### G3 — FAIL: cleanup worker (FD-11 retention) не реализован

- `grep cleanup_worker | retention | deletion_eligibility` — **0 реализаций** (только docstring'и: `port.py:74-77`,
  `s3.py:115-116/550`, `reconciler.py:47/86`).
- Существующие workers — НЕ storage FD-11:
  - automation S5b `reconciliation_total` — scheduler reconcile (automation-контур);
  - `ai/pipeline orphan_cleanup_daily` — knowledge-graph (AI-контур).

### Почему BLOCKED по G НЕ блокирует write-path S3-07

> Цитата вердикта аудитора 07D: включение S3-writes **не создаёт sync-delete рисков**; user-facing logical
> delete **ещё не существует**; контуры разделены (G4 PASS). FD-11 контур — отдельный пакет Enablement Plan.

Обоснование (из фактов 07D):

- **G1 PASS** — в request-path физического удаления нет в принципе: нет DELETE endpoint'а для Document,
  `transition_document` меняет только `status`, примитив `delete_object` вызывается только из probe-sentinel
  (`service.py:177`) и из reconciler'а dead-by-config (`reconciler.py:763`). Включение S3-writes не добавляет
  ни одного нового вызова физического удаления.
- **G4 PASS** — контуры разведены: orphan (нет canonical-строки, незавершённый DB commit, FD-03) и
  нормально удалённый/архивированный Document (FD-11) — **разные lifecycle**; orphan reconciler FD-11 строки
  не трогает (решение пользователя от 2026-08-15 зафиксировано).
- **G5 PASS** — даже примитив delete безопасен под версионированием (delete marker, исторические версии живы).
- Следствие: G2/G3 — **пробел готовности будущего FD-11 контура**, а не дефект текущего write-path. Путь
  к GO по S3-07: фиксация G2/G3 как known gap (данный план) → Enablement Plan → отдельное исполнение FD-11
  пакета (F1–F6) по решению пользователя (§6 (а)).

---

## 2. Требования FD-11 (freeze + gate §3.G)

Из `architecture-freeze` / gate G (критерий pass/fail, `realtoros-s3-07-enablement-gate.md` §3.G):

1. **Delete = logical only**. Физическое удаление объектов никогда не выполняется синхронно в request-path.
   Единственная точка физического удаления — cleanup worker (out-of-band runtime), и только после retention.
2. **`deletion_eligibility_timestamp` выставляется при delete-запросе**. Логическое удаление фиксирует момент,
   с которого объект становится кандидатом на hard-delete (время = момент запроса + retention-период).
3. **Cleanup worker выполняет hard-delete только после retention**: выбирает строки
   `deletion_eligibility_timestamp IS NOT NULL AND deletion_eligibility_timestamp <= NOW()`
   (и `storage_provider='s3'`), физически удаляет объект целиком (все версии + delete markers — полный purge),
   работает bounded, fail-closed, идемпотентно/restart-safe.
4. **Audit + rollback window**: логическое удаление аудируется (кто/когда/какой документ); до истечения
   retention окна операция обратима (снять eligibility / восстановить status); после hard-delete объект
   невосстановим средствами приложения (rollback — только из бэкапов MinIO).
5. **Никогда sync physical delete в запросе** — инвариант G1 сохраняется и после внедрения FD-11.

---

## 3. Пакет FD-11 (F1–F6)

> Общие правила для всех пакетов:
> - **Код-изменение** исполняется ТОЛЬКО после явного OK пользователя (§5 Scope guard, §6 (а)).
> - **Флаги не трогаются**: состояние `(local, 0, 1)` сохраняется; ни один пакет не включает S3-writes.
> - **Rollback**: код — `git revert` (все пакеты аддитивны); миграция 059 — `alembic downgrade 058...`
>   (см. F1/F6); worker — остановка runtime'а/джоба.
> - **Метрики — без labels** (инвариант D2 07C): отдельные имена-счётчики вместо label-измерений;
>   org/document/key/user id в метриках запрещены (допустимы только в structlog-логах).
> - **Миграции применяются оператором** (`alembic upgrade head`), НЕ auto-apply (питфол проекта).

### F1 — Миграция 059: `deletion_eligibility_timestamp` (закрывает G2)

**Цель**: добавить в `public.document_intake` nullable-колонку `deletion_eligibility_timestamp TIMESTAMPTZ`.

**Объём (файл)**: `backend/migrations/versions/059_document_deletion_eligibility.py` — по образцу
`058_document_storage_columns.py`:

- `revision = "059_document_deletion_eligibility"`, **`down_revision = "058_document_storage_columns"`**
  (фактический head на момент плана; точное имя файла/ревизии — проверить при исполнении, не выдумывать).
- Строго **additive**, **nullable**: `op.add_column("document_intake", sa.Column("deletion_eligibility_timestamp", sa.TIMESTAMP(timezone=True), nullable=True))`.
- **Idempotent, inspector-guarded** (паттерн 058: `_existing_columns(bind)` + `if name not in existing`),
  чтобы повторный запуск на частично применённой БД был безопасен.
- **Downgrade**: guarded `op.drop_column` (только если колонка присутствует).
- **Scope-решение (определено)**: минимальный — **одна колонка** `deletion_eligibility_timestamp`.
  Отдельные `deleted_at`/`deleted_by` в 059 НЕ добавляются: момент логического удаления уже покрывается
  `updated_at` + audit-логом (structlog), `deleted_by` — audit-контекстом; при необходимости расширяются
  отдельной аддитивной миграцией по решению пользователя. Никаких CHECK/NOT NULL/index — статус
  `document_intake.status` это plain `TEXT` без CHECK (проверено в 048 DDL), добавление нового терминального
  статуса DELETED (F2) НЕ требует изменения схемы.
- **НЕ auto-apply**: оператор применяет явно (`cd backend && alembic upgrade head`); приложение миграции
  не исполняет (питфол проекта).

**Rollback**: `alembic downgrade 059_document_deletion_eligibility` → колонка удаляется, данные (status,
storage-колонки) не затронуты.

**Operational impact**: нулевой до включения FD-11-контура — колонка пустая (NULL), существующие строки
и запросы не меняются.

**Код-изменение**: **ДА** (миграция). **Приоритет**: первый (F2/F3 зависят от колонки).

### F2 — Логический delete (метод в `document_lifecycle.py`) (закрывает G2-семантику)

**Цель**: доменный метод логического удаления: выставляет `deletion_eligibility_timestamp`, переводит документ
в новый терминальный статус, НЕ трогает объект в S3, сохраняет storage-колонки для audit.

**Объём (файлы/модули)**:

- `backend/services/document_lifecycle.py`:
  - `Document`: новое поле `deletion_eligibility_timestamp: datetime | None = None` (nullable, по образцу
    storage-полей стр. 69–78);
  - `TERMINAL_STATES` += `"DELETED"`; `VALID_TRANSITIONS["DELETED"] = []` (терминальный; переход НЕ из
    DELETED — `transition_document` уже блокирует терминальные состояния, стр. 108–109). Статус —
    Python-side, CHECK-constraint в БД нет (проверено: 048 DDL);
  - новый метод/функция `mark_deleted(doc, retention: timedelta, actor_id="system") -> str | None`:
    - guard: уже `DELETED` → no-op/ошибка; пустой `storage_key`/`storage_provider != 's3'` → ошибка
      («локальные/legacy строки не удаляются»);
    - `doc.status = "DELETED"`; `doc.deletion_eligibility_timestamp = now + retention`; `doc.updated_at = now`;
    - **не вызывает** `ObjectStoragePort.delete` (логический delete не касается S3);
    - audit: `logger.info("document_deleted_logical", document_id, actor_id, eligibility_timestamp, ...)`
      (structlog; секреты/DSN не логируются);
  - `DocumentRepository.save/get/list_by_status`: включить `deletion_eligibility_timestamp` в INSERT/UPDATE
    (ON CONFLICT-ветку) и в чтение (по образцу storage-колонок, стр. 236–262/299–321);
  - `update_status`: не даёт перейти из/в `DELETED` иначе как через `mark_deleted` (guard).
- **Эндпоинт — НЕ входит в минимальный объём**: user-facing logical delete API ещё не существует; вопрос
  «метод + DELETE endpoint» — решение пользователя (§6 (в)). Минимально для S3-07/G2: метод, вызываемый
  из сервисного/переходного контура; endpoint — отдельный пакет, согласуемый с продуктовым контуром
  (это domain-layer сущность, Product Layer, не Platform).

**Fail-closed**: метод не выполняет никаких операций со storage; при любой ошибке — исключение/ошибка
наружу, частичного состояния нет (один UPDATE).

**Rollback (audit window)**: до наступления eligibility — оператор очищает `deletion_eligibility_timestamp`
и возвращает `status` (SQL-обновление, документируется в runbook F6). После hard-delete — только бэкапы.

**Operational impact**: контур не активен (никто не вызывает `mark_deleted`), колонка остаётся NULL.

**Код-изменение**: **ДА** (lifecycle + repository). **Приоритет**: второй (после F1).

### F3 — Cleanup worker (retention consumer) (закрывает G3)

**Цель**: отдельный out-of-band runtime (по образцу `reconciler.py`: CLI + модуль), который hard-delete'ит
S3-объекты логически удалённых документов ПОСЛЕ retention, с **полным purge версий и delete markers**
(`list_object_versions` + `delete_objects` по `VersionId`), bounded scan, fail-closed, метриками и audit-логом.

**Объём (файлы/модули)**:

- **Новый модуль**: `backend/infrastructure/storage/retention_worker.py` (+ регистрация в пакете) —
  структура по образцу `reconciler.py`:
  - константы: `FD11_RETENTION_PERIOD: timedelta` (дефолт по решению пользователя, §6 (б); рекомендация
    **30 дней**, настраиваемый параметр — env `FD11_RETENTION_PERIOD` или аргумент CLI);
  - выборка кандидатов (canonical DB, `public.document_intake`):
    `SELECT ... WHERE deletion_eligibility_timestamp IS NOT NULL AND deletion_eligibility_timestamp <= NOW()
     AND storage_provider='s3' AND storage_key IS NOT NULL [AND organization_id = %s] ORDER BY deletion_eligibility_timestamp
     LIMIT %s` — **bounded scan** (лимит строк за проход, напр. 100; per-org итерация, пагинация страниц листинга
     `page_size=1000`), restart-safe/идемпотентный (состояния между запусками нет);
  - для каждой строки: `list_object_versions(Bucket, Key)` → собрать все `VersionId` (версии + delete markers) →
    `delete_objects` (батчами до 1000, `Objects=[{Key, VersionId}...]`) → **полный purge**; verify после
    удаления (`head_object` → `ObjectNotFound` или `exists()=False`), иначе — ошибка;
  - **fail-closed**: любое исключение (list/delete/verify, DB outage, `StorageUnavailable`) → `errors_total++`,
    строка/org пропускается, НЕ удаляется, `last_success_timestamp` НЕ продвигается при аварийном прогоне
    (паттерн reconciler'а: abort на granularity org/row, прогон продолжается со следующей); dry-run —
    **ноль мутаций**;
  - **не трогает** orphan-объекты (нет canonical-строки — зона reconciler'а, P3, не пересекаться) и строки
    с `storage_provider != 's3'` / пустым key (local/legacy — пропуск);
  - **audit-лог** (structlog): `fd11_purge_started` / `fd11_purge_completed` (document_id, org, key,
    version_count, marker_count) / `fd11_purge_failed` / `fd11_purge_dry_run`; DSN/секреты не логируются;
  - **метрики label-less** по образцу `OrphanMetrics` (`reconciler.py:166-181`, паттерн `AutomationMetrics`):
    `storage_fd11_scan_total`, `storage_fd11_eligible_total`, `storage_fd11_deleted_total`,
    `storage_fd11_errors_total` (counters) и `storage_fd11_last_success_timestamp` (gauge);
    класс `FD11Metrics` (thread-safe, без label-измерений).
- **Порт**: `ObjectStoragePort` требует **новый примитив** для purge версий — контрактное расширение,
  напр. `async def purge_versions(ref, org_id) -> PurgeResult(versions_deleted, markers_deleted)` — по образцу
  `delete` (`port.py:70-79`): raw infra-примитив, решение о вызове принадлежит lifecycle/FD-11, метод НЕ
  консультирует retention-состояние. Реализация в `S3StorageAdapter` (`s3.py`): `list_object_versions` +
  `delete_objects` c `VersionId`; ошибки — через `_translate_error` (302–327), fail-closed. (Текущий
  `delete` остаётся delete-marker-only — G5-семантика для reconciler'а.)
- **CLI** (по образцу `reconciler.py:793-846`):
  `python -m backend.infrastructure.storage.retention_worker --dry-run [--org ORG] [--limit N] [--page-size N] [--dsn DSN]`;
  `--dry-run` — default (ноль мутаций), `--no-dry-run` — реальный purge (включение — решение пользователя,
  §6 (а)/(г)); противоречие `--dry-run` + `--no-dry-run` → `ValueError` (fail-closed, паттерн reconciler'а).
- **Runtime**: отдельный от reconciler'а (scheduler-джоб / systemd timer / ручной CLI) — конфигурация
  рантайма (частота, приоритет относительно P3-джоба) — операционное решение при исполнении.

**Rollback**: остановка runtime'а (прогоны идемпотентны); `git revert` кода; в dry-run удалений нет;
`--no-dry-run` включается только после observation-периода dry-run (паттерн решений 07C по orphan hard-delete).

**Operational impact**: до включения FD-11-контура и появления eligible-строк — метрики на нуле, прогоны
пустые; становится значимым только после (local→s3) и логических удалений.

**Код-изменение**: **ДА** (порт + адаптер + worker + метрики + CLI). **Приоритет**: третий (зависит от F1/F2).

### F4 — Тесты (unit + integration real MinIO + PG)

**Цель**: доказать контракт FD-11: logical delete → eligibility timestamp → worker hard-delete после retention
→ объект и все версии удалены; границы контуров с reconciler'ом.

**Объём**:

- **Unit (mocked port + fake repo)**: `mark_deleted` выставляет `now + retention`, статус DELETED, ноль
  вызовов storage; guard'ы (уже DELETED, non-s3/пустой key); выборка eligible-строк (порог времени);
  dry-run — ноль мутаций; fail-closed на ошибках порта (строка пропущена, `errors_total++`);
  `--dry-run`+`--no-dry-run` → ValueError.
- **Integration (real MinIO + PostgreSQL; паттерн P3c, `backend/tests/integration/`)**: загрузка объекта
  в versioned bucket → логическое удаление (строка в БД с eligibility) → прогон worker'а с инъекцией
  «текущего времени» за границу retention → `list_object_versions` пуст (все версии + markers удалены),
  `exists()=False`; eligibility не наступило → объект жив; **FD-11-строка НЕ классифицируется reconciler'ом
  как orphan** (G4 cross-test, прогон существующего P3-reconciler'а); **worker не трогает orphan-объекты**
  (нет canonical-строки); строки `storage_provider != 's3'` / `storage_key IS NULL` пропускаются.
- Набор тестовых org/объектов — отдельные от pre-existing G6-объектов (не пересекаться с cleanup-org-*,
  idempotent-org-*, integration-tests-*).

**Rollback**: тесты не трогают production (изолированные org/bucket-префиксы); при поломке — `git revert`.

**Код-изменение**: **ДА** (тесты). **Приоритет**: четвёртый (после F3).

### F5 — Экспорт/наблюдаемость: подключение в `/metrics` (зависимость от P1)

**Цель**: FD-11-метрики (F3) экспортируются живым `/metrics` рядом с storage-метриками.

**Объём**: после реализации **P1 (07C, storage-метрики; НЕ реализован)** — добавить источник FD-11-метрик в
`metric_sources` (`main.py:594-628`, `metric_sources` на стр. 603–613 — по факту P1): `FD11Metrics` в
экспортёр рядом со `StorageMetrics`; label-гигиена D2 сохраняется (0 label-наборов).

**Зависимость**: **P1 из 07C не сделан** — F5 не может быть исполнен до P1 (общий узел wiring в `main.py`).
До P1 наблюдаемость FD-11 обеспечивают structlog-события worker'а и `FD11Metrics.snapshot()` (внутримодульный,
по образцу `AutomationMetrics.snapshot()` / `/health/metrics`).

**Код-изменение**: **ДА** (wiring в main.py — совместно с P1). **Приоритет**: пятый (после P1 07C).

### F6 — Документация / runbook / rollback

**Цель**: операционные процедуры FD-11-контура.

**Объём** (docs-only, разделы в этом документе и/или отдельный runbook-файл):

- Применение миграции 059 оператором (`alembic upgrade head`), проверка `information_schema.columns`.
- Включение контура: dry-run прогоны worker'а (наблюдение), затем `--no-dry-run` (по решению §6 (а)/(г));
  частота/рантайм.
- **Rollback**: (1) до eligibility — снять timestamp/восстановить status (SQL, документированный шаблон);
  (2) откат миграции — `alembic downgrade 059_document_deletion_eligibility`; (3) откат кода — `git revert`;
  (4) после hard-delete объект невосстановим приложением — только бэкапы MinIO.
- **Alert-идеи** (проверяются после provisioning — вне данного плана):
  - `FD11CleanupFailed` — рост `storage_fd11_errors_total` за окно / застой `storage_fd11_last_success_timestamp`
    (> 2× интервала прогона) → warning/critical;
  - `FD11EligibleBacklog` — `storage_fd11_eligible_total` не убывает при росте `scan_total` → warning
    (worker буксует/не запущен).

**Код-изменение**: **НЕТ** (docs). **Приоритет**: шестой (замыкающий).

---

## 4. Зависимости и порядок

- **Независимость от P1/P2 (07C)**: F1–F4, F6 не зависят от метрик/логирования P1/P2 — пакет FD-11 можно
  исполнять **параллельно** с P1/P2 (единственная точка пересечения — F5, общий узел `metric_sources` в
  `main.py`, исполняется после P1).
- **Внутренние зависимости**: F2 ← F1 (колонка); F3 ← F1+F2 (колонка + семантика mark_deleted);
  F4 ← F2+F3; F5 ← F3+P1(07C); F6 — последний.
- **Рекомендованный порядок**: **F1 (оператор) → F2 → F3 → F4 → [P1 07C] → F5 → F6**; альтернатива —
  по решению пользователя §6 (а).

| Шаг | Пакет | Закрывает | Пере-аудит после шага |
|---|---|---|---|
| 1 | F1 (миграция 059) | G2 (колонка) | проверка `information_schema` (колонка есть, nullable) |
| 2 | F2 (логический delete) | G2 (семантика: timestamp при delete-запросе) | 07D re-audit G2 |
| 3 | F3 (cleanup worker) | G3 | 07D re-audit G3 (worker, retention, audit, purge) |
| 4 | F4 (тесты) | доказательство контракта | 07D re-audit G (тесты rollback/границ) |
| 5 | F5 (после P1 07C) | наблюдаемость | 07C re-audit D (совместно с P1) |
| 6 | F6 (docs/runbook) | операционные процедуры | 07D re-audit G (audit + rollback window задокументированы) |

После шагов 1–4: **07D re-audit секции G** → ожидаемый вердикт **G2/G3 PASS** (E уже 8/8 PASS, не
перепроверяется). Итоговый GO по S3-07 по-прежнему зависит от остальных направлений (A/B/C/D/F/H) и C1–C4.

---

## 5. Scope guard

Данный REMEDIATION-ПЛАН **НЕ включает** (и не исполняет):

- **изменения кода** (F1–F5) — **ТОЛЬКО после явного OK пользователя**; до OK пакеты существуют как
  спецификация в §3;
- **orphan reconciler (P3, FD-04)** — реализован полностью (d4457cb, de33c75, 943ecf5, 168 passed),
  **не трогается**; включение его hard-delete-фазы — отдельный более поздний срез по отдельному решению;
- **любые переключения production-флагов**: `STORAGE_BACKEND`, `STORAGE_S3_WRITES_ENABLED`,
  `STORAGE_LEGACY_READ_FALLBACK_ENABLED` остаются `(local, 0, 1)`; переходы rollout-последовательности —
  только в отдельном Enablement Plan;
- **HTTP-идемпотентность** — scope-out S3-07 (решение пользователя от 2026-08-15);
- **alerts provisioning** (Prometheus/Alertmanager) — отдельный пакет P2 07C после discovery;
- **legacy-миграцию** (`storage_uri`, pre-S3 строки) и ручную очистку pre-existing G6-объектов
  (cleanup-org-*, idempotent-org-*, integration-tests-*, integration-gate/manual) — операторская процедура
  (`mcli rm --versions`) или reconciler при enablement, НЕ в F1–F6;
- изменения creds/policy MinIO, схемы БД сверх F1, рестарты сервисов, systemd-юнитов;
- **изменение gate-файла** `realtoros-s3-07-enablement-gate.md` (данный документ — отдельный артефакт);
- печать секретов/DSN в любых артефактах и логах.

---

## 6. Решения, требующие пользователя

| # | Решение | Варианты | Влияние |
|---|---|---|---|
| (а) | **Исполнять FD-11 пакет (F1–F6) сейчас или принять G2/G3 как known gap** | Сейчас (исполнить F1–F6, затем 07D re-audit G) или known gap → Enablement Plan → продолжить к P1 (07C) | Порядок работ: FD-11 vs P1; known gap фиксируется в Enablement Plan и не блокирует GO по write-path (G2/G3 не блокируют, §1) |
| (б) | **Retention-период** (до hard-delete) | Дефолт **30 дней** (рекомендация), настраиваемый (`FD11_RETENTION_PERIOD`); или иное значение (7/14/90/180) | Окно audit+rollback (FD-11 требование 4); ёмкость хранилища до purge; согласование с продуктовыми требованиями к хранению документов |
| (в) | **User-facing logical delete API** | (1) минимально: только метод `mark_deleted` (вызывается из сервисного/переходного контура); (2) метод + DELETE endpoint в `routes/documents.py` (отдельный пакет, согласование с продуктовым контуром) | G2/G3 закрываются в обоих вариантах (контур готовности); endpoint — продуктовое решение (кто/когда вызывает логическое удаление) |
| (г) | **Полный purge версий vs delete-marker-only** | **Полный purge** (list_object_versions + delete_objects по VersionId + markers) для FD-11 (рекомендация: осознанное удаление должно физически удалять) или delete-marker-only (как у reconciler'а) | Соответствие «hard-delete после retention» (буква gate G); остаточные версии при delete-marker-only противоречат смыслу retention |
| (д) | **Миграция 059 применяется оператором** | OK (оператор `alembic upgrade head`, как 058 и все предыдущие) или иная процедура | Соответствие питфолу проекта «миграции НЕ auto-apply»; версия head после применения |

---

## 7. NOT VERIFIED / оговорки

- Все факты аудита 07D от 2026-08-15 взяты как база и в рамках данного документа **не перепроверялись**
  (задание: «факты, не перепроверяй»).
- Pre-existing тестовые объекты (G6): cleanup-org-* (9 версий/0 markers/9 ключей, age ~2.5 ч < 24 h),
  idempotent-org-* (8 версий/6 markers, latest=marker → невидим), integration-tests-* (32+32),
  integration-gate/manual (1+1); в `document_intake` s3-строк для этих org НЕТ (только test-org-* ×7).
  Очистка — операторская (`mcli rm --versions`) или reconciler при enablement; детали НЕ перепроверялись.
- Точное имя файла/ревизии 059 и отсутствие конфликта ревизий — проверяется при исполнении F1
  (в плане: `down_revision = "058_document_storage_columns"`).
- Наличие `list_object_versions`/`delete_objects` в текущем адаптере и точный состав `metric_sources`
  (`main.py:603-613`) — проверяется при исполнении F3/F5 (порт требует расширения, §3 F3).
- Возможные валидаторы статусов в routes (белые списки) при добавлении `DELETED` — проверяется при
  исполнении F2 (в БД CHECK-constraint нет — проверено по 048 DDL).
- Эффективность worker'а против реального MinIO (скорость purge, нагрузка, пагинация версий) — NOT
  VERIFIED; проверяется интеграционными тестами F4 после реализации.
- Конфигурация рантайма worker'а (частота, приоритет относительно P3-джоба) — операционное решение при
  исполнении F3, в плане не фиксируется.

---

*Конец документа. Следующий шаг: решение пользователя по §6, затем исполнение выбранного пакета (код —
только после явного OK). После F1–F4 — 07D re-audit секции G (ожидаемо G2/G3 PASS); F5 — после P1 (07C).*
