# S3-09 — Retention Runtime (post-enablement stage, FD-11)

> **Historical record.** Любой `alembic upgrade head` ниже — исторический контекст, не поддерживаемый шаг установки; см. `backend/migrations/README`.

> **Статус**: S3-09 **RETENTION RUNTIME** — **post-enablement stage**, **НЕ исполняется сейчас**.
> **Решение пользователя (2026-08-15)**: G2/G3 из S3-07D приняты как **ACCEPTED DEFERRED GAP** —
> не блокируют write-path S3-07; синхронного физического удаления нет, orphan cleanup отделён,
> риск преждевременного hard-delete отсутствует. FD-11 retention контур оформляется как **отдельный
> post-enablement stage S3-09**, чтобы не потерялся.
> **07D формализован (2026-08-15)**: **E = PASS** (8/8), **G1 = PASS**, **G2/G3 = ACCEPTED DEFERRED GAP**,
> **Write-enable blocker = NO**, **FD-11 full completion = DEFERRED** (в S3-09).
> **Режим**: **DOCS-ONLY** — это **определение stage**, а не план исполнения сейчас. Никаких изменений
> кода, конфигов, флагов, creds, policy, схемы БД, миграций, gate-файла и существующих документов.
> Код-изменения пакета F1–F6 — **только после полного завершения S3-07** (GO + enablement + observation)
> и **явного OK пользователя на каждый пакет**.
> **База фактов**: отчёт S3-07D от 2026-08-15 (`references/s3-07d-e-g-audit.md`) и план
> `realtoros-s3-07d-fd11-retention-plan.md` (пакет F1–F6) — факты зафиксированы, повторно не перепроверялись.
> **Связанные артефакты**: `realtoros-s3-07-enablement-gate.md` (определение gate A–H, FD-11 = §3.G),
> `realtoros-s3-07d-fd11-retention-plan.md` (исходный пакет F1–F6, решения (а)–(д)),
> `realtoros-s3-07c-remediation-plan.md` (P1–P4; P3 реализован — 168 passed),
> `realtoros-s3-07c2-retry-spec.md` (закрытие C2).

---

## 1. Статус

- Этап: **S3-09 RETENTION RUNTIME** — post-enablement stage программы S3 (после S3-07/S3-08-трека).
- Формализация статуса 07D (решение пользователя 2026-08-15):

| Аспект | Статус |
|---|---|
| E — Reconciliation (FD-03/FD-04, 8/8) | ✅ **PASS** |
| G1 — Delete = logical only (нет DELETE endpoint, `delete_object` только в примитиве) | ✅ **PASS** |
| G2 — `deletion_eligibility_timestamp` (миграция 059) | ⏸ **ACCEPTED DEFERRED GAP** → S3-09 F1 |
| G3 — FD-11 cleanup worker (retention) | ⏸ **ACCEPTED DEFERRED GAP** → S3-09 F2+F3 |
| G4 — Разделение lifecycle (orphan vs FD-11), G5 — version-aware delete, G6 — observation | ✅ **PASS** |
| Write-enable blocker (S3-07) | **NO** |
| FD-11 full completion | **DEFERRED** — stage S3-09 |

- **S3-07 продолжается БЕЗ FD-11** (по решению пользователя 2026-08-15): оставшийся путь gate —
  **P1 (07C-метрики) → 07C re-audit → P2 (логирование/JSON) → P4 (alerts) → 07E → 07F → 07G → 07R**;
  затем enablement и observation-период. FD-11 контур при этом не теряется — он зафиксирован как
  отдельный stage S3-09 (данный документ).
- Действующие флаги на момент фиксации (S3-07A, не перепроверялись): `(local, 0, 1)` — S3 writes
  в production НЕ включены; переходы rollout-последовательности — только в отдельном Enablement Plan.

---

## 2. Обоснование: почему FD-11 НЕ блокирует write-path S3-07

> Цитата вердикта аудитора 07D (зафиксирована в `realtoros-s3-07d-fd11-retention-plan.md` §1):
> «включение S3-writes **не создаёт sync-delete рисков**; user-facing logical delete **ещё не
> существует**; контуры разделены (G4 PASS). FD-11 контур — отдельный пакет Enablement Plan».

> Цитата отчёта re-audit (`references/s3-07d-e-g-audit.md`, Verdict):
> *"Does NOT block the S3-07 write-path: no sync physical delete exists anywhere in the request path;
> orphan vs FD-11 lifecycles are strictly separated."*

Обоснование по фактам 07D:

- **G1 PASS** — в request-path физического удаления нет в принципе: DELETE endpoint'а для Document нет
  (routes: list/get/upload/status/transition/mark-ready), `transition_document` меняет только `status`
  (`document_lifecycle.py:104-117`), примитив `delete_object` (`s3.py:546-565`) вызывается только из
  probe-sentinel (`service.py:177`) и из reconciler'а dead-by-config (`reconciler.py:763`).
  **Включение S3-writes не добавляет ни одного нового вызова физического удаления.**
- **G4 PASS** — контуры разведены: orphan (нет canonical-строки, незавершённый DB commit, FD-03) и
  нормально удалённый/архивированный Document (FD-11) — **разные lifecycle**; reconciler классифицирует
  orphan ТОЛЬКО при полном отсутствии canonical-строки (SQL без status filter), FD-11-строки не трогает.
- **G5 PASS** — даже примитив delete безопасен под версионированием (delete marker, исторические версии живы).
- **Риск преждевременного hard-delete отсутствует**: hard-delete в коде не существует нигде —
  ни синхронно в запросе, ни в out-of-band runtime (reconciler hard-delete dead by config).

**Что именно отложено (deferred)** — всё, что относится к будущему FD-11 контуру:

- `deletion_eligibility_timestamp` — колонка (миграция 059) — закрывает G2;
- `mark_deleted` — метод логического удаления в `document_lifecycle.py` — закрывает G2-семантику;
- retention cleanup worker — out-of-band runtime (F3) — закрывает G3;
- полный purge всех версий + delete markers (расширение примитивами порта) — G5-расширение.

Следствие: G2/G3 — **пробел готовности будущего FD-11 контура**, а не дефект текущего write-path;
write-path S3-07 к GO не блокируется, FD-11 исполняется отдельным stage S3-09.

---

## 3. Определение stage S3-09

- **Вход (entry criteria)**: полный **GO по S3-07** (все направления A–H PASS + 07R, условия C1–C4
  закрыты) **+ enablement S3-writes + observation-период**. До этого момента S3-09 не стартует
  (Scope guard, §6). Относительный порядок S3-09 и S3-08 (legacy-миграция) — операционное решение
  при исполнении (NOT VERIFIED, §8).
- **Цель (goal)**: реализовать полный FD-11 retention контур и закрыть секцию G gate-аудита 07D:
  `mark_deleted` (logical delete) → `deletion_eligibility_timestamp` (момент запроса + retention=30d) →
  cleanup worker hard-delete **после** наступления eligibility → **полный purge** всех object versions
  + delete markers; с audit-логом, rollback-окном, label-less метриками и наблюдаемостью в `/metrics`.
- **Выход (exit criteria)**: **G2/G3 закрыты** — секция G отчёта 07D полностью **PASS (G1–G6)**;
  FD-11 full completion = **DONE** (снятие статуса DEFERRED); контур работает в production
  (dry-run → observation → non-dry-run) и покрыт runbook'ом/rollback-процедурами (F6).
- **Характер**: это **определение stage** (спецификация пакетов и зафиксированные решения
  пользователя), **НЕ план исполнения сейчас**. Исполнение — отдельными пакетами F1–F6 после
  выполнения entry criteria, с operator approval на каждый пакет.

---

## 4. Пакет F1–F6 (перенесён из `realtoros-s3-07d-fd11-retention-plan.md`, с решениями пользователя)

> Общие правила (перенесены из плана FD-11): код-изменение — только после явного OK пользователя;
> флаги не трогаются; rollback — `git revert` (пакеты аддитивны) + downgrade 059 + остановка runtime;
> **метрики без labels** (инвариант D2 07C; org/document/key/user id в метриках запрещены — допустимы
> только в structlog-логах); **миграции применяются оператором** (`alembic upgrade head`), НЕ auto-apply.

### F1 — Миграция 059: `deletion_eligibility_timestamp` (закрывает G2)

- **Цель**: добавить в `public.document_intake` nullable-колонку `deletion_eligibility_timestamp TIMESTAMPTZ`.
- **Объём** (`backend/migrations/versions/059_document_deletion_eligibility.py`, по образцу 058):
  - `revision = "059_document_deletion_eligibility"`, **`down_revision = "058_document_storage_columns"`**
    (фактический head на момент плана; точное имя файла/ревизии — проверить при исполнении);
  - строго **additive, nullable**, **idempotent, inspector-guarded** (паттерн 058: `_existing_columns(bind)`
    + `if name not in existing`); guarded downgrade (`op.drop_column`);
  - минимальный scope: **одна колонка**; отдельные `deleted_at`/`deleted_by` НЕ добавляются
    (момент удаления покрывается `updated_at` + audit-логом; при необходимости — отдельная аддитивная
    миграция по решению пользователя); CHECK/NOT NULL/index — нет.
- **Зафиксированное решение пользователя (д)**: миграция 059 — **НЕ сейчас**; исполняется в S3-09
  ПОСЛЕ завершения S3-07 enablement gate, с **отдельным backup до применения** и **rollback-планом**
  (`alembic downgrade 059_document_deletion_eligibility`) и **operator approval**.
- **НЕ auto-apply**: оператор применяет явно (`cd backend && alembic upgrade head`).
- **Код-изменение**: ДА (миграция). **Приоритет**: первый (F2/F3 зависят от колонки).

### F2 — Логический delete: метод `mark_deleted` (закрывает G2-семантику)

- **Цель**: доменный метод логического удаления: переводит документ в новый терминальный статус,
  выставляет `deletion_eligibility_timestamp`, **НЕ трогает объект в S3**, сохраняет storage-колонки.
- **Объём** (`backend/services/document_lifecycle.py`):
  - `Document`: новое nullable-поле `deletion_eligibility_timestamp: datetime | None = None`;
  - `TERMINAL_STATES += "DELETED"`; `VALID_TRANSITIONS["DELETED"] = []` (терминальный; статус —
    Python-side: `document_intake.status` это plain `TEXT` без CHECK-constraint (048 DDL) → новый
    терминальный статус **НЕ требует изменения схемы**);
  - `mark_deleted(doc, retention: timedelta, actor_id="system")`: guard (уже DELETED → no-op/ошибка;
    пустой `storage_key`/`storage_provider != 's3'` → ошибка — local/legacy строки не удаляются);
    `doc.status = "DELETED"`; `doc.deletion_eligibility_timestamp = now + retention`; `doc.updated_at = now`;
    **не вызывает** `ObjectStoragePort.delete`; audit structlog
    (`document_deleted_logical`, document_id, actor_id, eligibility_timestamp — секреты/DSN не логируются);
  - `DocumentRepository.save/get/list_by_status`: включить колонку в INSERT/UPDATE (ON CONFLICT-ветку)
    и чтение; `update_status` не даёт перейти из/в `DELETED` иначе как через `mark_deleted`.
- **Зафиксированное решение пользователя (в)**: logical delete — **сначала ТОЛЬКО метод
  `mark_deleted` (application/service method)**, **БЕЗ нового endpoint в этом пакете**; endpoint —
  отдельный продуктовый пакет, согласуемый с Product Layer (вне S3-09).
- **Зафиксированное решение пользователя (б)**: **retention period = 30 дней**, настраиваемый —
  константа/env `FD11_RETENTION_PERIOD`; `deletion_eligibility_timestamp = now + 30d`.
- **Fail-closed**: метод не выполняет операций со storage; при ошибке — исключение наружу,
  частичного состояния нет (один UPDATE).
- **Код-изменение**: ДА (lifecycle + repository). **Приоритет**: второй (после F1).

### F3 — Retention cleanup worker (закрывает G3)

- **Цель**: отдельный out-of-band runtime (по образцу `reconciler.py`: CLI + модуль), который
  hard-delete'ит S3-объекты логически удалённых документов ПОСЛЕ retention, с **ПОЛНЫМ purge версий
  и delete markers**, bounded scan, fail-closed, метриками и audit-логом.
- **Объём** (`backend/infrastructure/storage/retention_worker.py` + расширение порта):
  - константа `FD11_RETENTION_PERIOD` (**30d**, настраиваемая — env/CLI-аргумент);
  - выборка кандидатов (canonical DB): `WHERE deletion_eligibility_timestamp IS NOT NULL
    AND deletion_eligibility_timestamp <= NOW() AND storage_provider='s3' AND storage_key IS NOT NULL
    [AND organization_id = %s] ORDER BY ... LIMIT %s` — **bounded scan** (лимит строк за проход,
    per-org итерация, пагинация листинга), restart-safe/идемпотентный (состояния между запусками нет);
  - на строку: `list_object_versions(Bucket, Key)` → собрать **все** `VersionId` (версии + delete
    markers) → `delete_objects` батчами до 1000 → **полный purge**; verify после удаления
    (`head_object` → `ObjectNotFound`), иначе — ошибка;
  - **Порт**: новый контрактный примитив `purge_versions(ref, org_id) -> PurgeResult(versions_deleted,
    markers_deleted)` по образцу `delete` (`port.py:70-79`) — raw infra-примитив, решение о вызове
    принадлежит lifecycle/FD-11; реализация в `S3StorageAdapter` (`s3.py`) через `list_object_versions`
    + `delete_objects` с `VersionId`, ошибки — через `_translate_error`, fail-closed; текущий `delete`
    остаётся delete-marker-only (G5-семантика для reconciler'а);
  - **fail-closed**: любое исключение (list/delete/verify, DB outage, `StorageUnavailable`) →
    `errors_total++`, строка/org пропускается и НЕ удаляется, `last_success_timestamp` НЕ продвигается
    при аварийном прогоне (паттерн reconciler'а: abort на granularity org/row, прогон продолжается);
    dry-run — **ноль мутаций**;
  - **НЕ трогает orphan-объекты** (нет canonical-строки — зона reconciler'а P3, контуры разделены, G4)
    и строки `storage_provider != 's3'` / пустой key (local/legacy — пропуск);
  - audit-лог (structlog): `fd11_purge_started/completed/failed/dry_run` (document_id, org, key,
    version_count, marker_count; DSN/секреты не логируются);
  - **метрики label-less** по образцу `OrphanMetrics` (класс `FD11Metrics`, thread-safe, без
    label-измерений): `storage_fd11_scan_total`, `storage_fd11_eligible_total`,
    `storage_fd11_deleted_total`, `storage_fd11_errors_total` (counters) +
    `storage_fd11_last_success_timestamp` (gauge);
  - **CLI**: `python -m backend.infrastructure.storage.retention_worker --dry-run [--org ORG]
    [--limit N] [--page-size N] [--dsn DSN]`; `--dry-run` — default; `--no-dry-run` — реальный purge;
    противоречие `--dry-run`+`--no-dry-run` → `ValueError` (fail-closed);
  - runtime (scheduler/systemd timer/ручной CLI) — конфигурация при исполнении.
- **Зафиксированное решение пользователя (г)**: physical purge — когда дойдём до FD-11 cleanup runtime —
  **ПОЛНЫЙ purge всех object versions + delete markers**, но **ТОЛЬКО после retention eligibility**
  и **ОТДЕЛЬНОГО dry-run/observation gate перед включением non-dry-run** (паттерн решений 07C
  по orphan hard-delete).
- **Код-изменение**: ДА (порт + адаптер + worker + метрики + CLI). **Приоритет**: третий (зависит от F1/F2).

### F4 — Тесты (unit + integration real MinIO + PG)

- **Цель**: доказать контракт FD-11 и границы контуров с reconciler'ом.
- **Объём**:
  - **Unit (mocked port + fake repo)**: `mark_deleted` выставляет `now + 30d`, статус DELETED,
    ноль вызовов storage; guard'ы (уже DELETED, non-s3/пустой key); выборка eligible-строк (порог
    времени); dry-run — ноль мутаций; fail-closed на ошибках порта (строка пропущена, `errors_total++`);
    `--dry-run`+`--no-dry-run` → ValueError;
  - **Integration (real MinIO + PostgreSQL; паттерн P3c)**: загрузка объекта в versioned bucket →
    логическое удаление (строка с eligibility) → прогон worker'а с **инъекцией «текущего времени»
    за границу retention** → `list_object_versions` пуст (**объект и ВСЕ версии + markers удалены**),
    `exists()=False`; eligibility не наступило → объект жив; **FD-11 строка НЕ классифицируется
    reconciler'ом как orphan** (G4 cross-test — прогон существующего P3-reconciler'а); **worker не
    трогает orphan-объекты**; строки non-s3/пустой key пропускаются;
  - тестовые org/объекты — отдельные от pre-existing G6-объектов (не пересекаться с cleanup-org-*,
    idempotent-org-*, integration-tests-*).
- **Код-изменение**: ДА (тесты). **Приоритет**: четвёртый (после F3).

### F5 — Экспорт/наблюдаемость: подключение `storage_fd11_*` в `/metrics`

- **Цель**: FD-11-метрики (F3) экспортируются живым `/metrics` рядом со storage-метриками.
- **Объём**: добавить источник `FD11Metrics` в `metric_sources` (`main.py`; узел wiring на стр.
  603–613 — по факту P1) рядом со `StorageMetrics`; label-гигиена D2 сохраняется (0 label-наборов).
- **Зависимость**: **P1 из 07C** — общий узел wiring в `main.py`; **P1 уже в работе**
  (по контексту 2026-08-15; фактический статус P1 при старте S3-09 перепроверяется, §8). До P1
  наблюдаемость FD-11 обеспечивают structlog-события worker'а и `FD11Metrics.snapshot()`.
- **Код-изменение**: ДА (wiring в main.py — совместно с P1). **Приоритет**: пятый (после P1 07C).

### F6 — Документация / runbook / rollback

- **Цель**: операционные процедуры FD-11-контура (docs-only).
- **Объём**:
  - применение миграции 059 оператором + проверка `information_schema.columns`;
  - включение контура: dry-run прогоны (наблюдение) → затем `--no-dry-run` (решение (г)); частота/рантайм;
  - **Rollback**: (1) до eligibility — снять timestamp / восстановить status (SQL-шаблон, документируется);
    (2) откат миграции — `alembic downgrade 059_document_deletion_eligibility`; (3) откат кода — `git revert`;
    (4) после hard-delete объект невосстановим приложением — только бэкапы MinIO;
  - **Alert-идеи** (проверяются после provisioning, вне S3-09):
    - `FD11CleanupFailed` — рост `storage_fd11_errors_total` за окно / застой
      `storage_fd11_last_success_timestamp` (> 2× интервала прогона) → warning/critical;
    - `FD11EligibleBacklog` — `storage_fd11_eligible_total` не убывает при росте `scan_total` → warning
      (worker буксует/не запущен).
- **Код-изменение**: НЕТ (docs). **Приоритет**: шестой (замыкающий).

---

## 5. Порядок исполнения S3-09

- **S3-09 — отдельный stage**: стартует ТОЛЬКО после **S3-07R (финальный review) + enablement
  S3-writes + observation-период** (§3, entry criteria). До этого пакеты F1–F6 существуют как
  спецификация §4 и НЕ исполняются.
- **Последовательность**: **F1 → F2 → F3 → F4 → F5 → F6** (внутренние зависимости: F2 ← F1;
  F3 ← F1+F2; F4 ← F2+F3; F5 ← F3+P1(07C); F6 — замыкающий). F1 применяется оператором;
  F5 — после завершения P1 (07C).
- **Пере-аудит 07D секции G после F1–F4**: ожидаемый вердикт **G2/G3 → PASS** (E уже 8/8 PASS,
  не перепроверяется; G1/G4/G5/G6 сохраняются). G2 пере-аудится после F1–F2, G3 — после F3–F4.
- **Отдельный backup/rollback план**: backup БД до применения 059; rollback-цепочка F6
  (до eligibility / downgrade 059 / `git revert` / бэкапы MinIO после hard-delete).
- **Operator approval на каждый пакет F**: ни один F не исполняется без явного OK пользователя;
  код-изменения — только после OK.

| Шаг | Пакет | Закрывает | Пере-аудит после шага |
|---|---|---|---|
| 1 | F1 (миграция 059) | G2 (колонка) | проверка `information_schema` (колонка есть, nullable) |
| 2 | F2 (`mark_deleted`) | G2 (семантика: timestamp при delete-запросе) | 07D re-audit G2 |
| 3 | F3 (cleanup worker) | G3 | 07D re-audit G3 (worker, retention, audit, purge) |
| 4 | F4 (тесты) | доказательство контракта | 07D re-audit G (тесты rollback/границ) |
| 5 | F5 (после P1 07C) | наблюдаемость | 07C re-audit D (совместно с P1) |
| 6 | F6 (docs/runbook) | операционные процедуры | 07D re-audit G (audit + rollback window задокументированы) |

---

## 6. Scope guard

S3-09 (и данный документ) **НЕ включает** и **НЕ исполняет**:

- **исполнение сейчас**: S3-09 стартует только после полного GO S3-07 + enablement + observation (§3);
  до этого — docs-only определение;
- **изменения write-path S3-07**: флаги (`STORAGE_BACKEND`, `STORAGE_S3_WRITES_ENABLED`,
  `STORAGE_LEGACY_READ_FALLBACK_ENABLED`) не трогаются; состояние `(local, 0, 1)` сохраняется;
  переходы rollout-последовательности — только в отдельном Enablement Plan S3-07;
- **orphan reconciler P3 (FD-04)**: реализован полностью (d4457cb, de33c75, 943ecf5, 168 passed),
  **не трогается**; его hard-delete-фаза — отдельный более поздний срез по отдельному решению;
- **HTTP-идемпотентность** — scope-out S3-07 (решение пользователя 2026-08-15), в S3-09 не входит;
- **alerts provisioning** (Prometheus/Alertmanager) — пакет P2/P4 07C после discovery, не в S3-09;
- **legacy-миграцию** (`storage_uri`, pre-S3 строки) — трек S3-08;
- **ручную очистку acceptance dataset ДО его использования** (§7): тестовый мусор бакета до dry-run
  ПЕРЕД enablement не чистится;
- изменения creds/policy MinIO, схемы БД сверх F1, рестарты сервисов/systemd-юнитов;
- **изменение gate-файла** `realtoros-s3-07-enablement-gate.md` и любых существующих документов
  (данный документ — отдельный артефакт);
- печать секретов/DSN в любых артефактах и логах.

---

## 7. Acceptance dataset (контролируемые данные для dry-run ПЕРЕД enablement)

- **Состав (G6 07D, 2026-08-15, не перепроверялось)**: pre-existing тестовые объекты бакета:
  `cleanup-org-*` (9 версий / 0 markers / 9 ключей, valid FD-04 metadata, НЕТ строк в `document_intake` →
  будущие кандидаты orphan ≥24h), `idempotent-org-*` (8 версий / 6 delete markers; latest=marker →
  невидимы `ListObjectsV2`, reconciler сканирует как 0 объектов), `integration-tests-*` (32+32 остаток),
  `integration-gate/manual` (1+1); в `document_intake` s3-строк для этих org НЕТ (только `test-org-*` ×7).
- **Решение пользователя (2026-08-15)**: тестовый мусор **НЕ чистить вручную** — использовать как
  **контролируемый acceptance dataset** для **dry-run reconciliation ПЕРЕД enablement**
  (production-like evidence; см. 07D G6) — доказательство классификации orphan-кандидатов
  на реальных данных бакета до включения S3 writes.
- **Штатное удаление после подтверждения classification**: reconciler non-dry-run при enablement
  ИЛИ операторская очистка (`mcli rm --versions` для версионного бакета) — по отдельному решению.
- **Evidence**: результаты dry-run по dataset (scan/candidate/eligible/deleted/errors, zero-mutation
  probe) фиксируются как evidence-артефакт перед enablement.

---

## 8. NOT VERIFIED / оговорки

- Все факты аудита 07D от 2026-08-15 взяты как база и в рамках данного документа **не перепроверялись**
  (задание: «факты, не перепроверяй»).
- Точное имя файла/ревизии 059 и отсутствие конфликта ревизий — проверяется при исполнении F1
  (в плане: `down_revision = "058_document_storage_columns"`).
- Наличие `list_object_versions`/`delete_objects` в текущем адаптере и точный состав `metric_sources`
  (`main.py:603-613`) — проверяется при исполнении F3/F5 (порт требует расширения, §4 F3).
- Возможные валидаторы статусов в routes (белые списки) при добавлении `DELETED` — проверяется при
  исполнении F2 (в БД CHECK-constraint нет — проверено по 048 DDL).
- Эффективность worker'а против реального MinIO (скорость purge, нагрузка, пагинация версий) —
  NOT VERIFIED; проверяется интеграционными тестами F4 после реализации.
- Конфигурация рантайма worker'а (частота, приоритет относительно P3-джоба) — операционное решение
  при исполнении F3, здесь не фиксируется.
- Относительный порядок S3-09 и S3-08 (legacy-миграция) — операционное решение при исполнении.
- Статус «P1 уже в работе» — по контексту 2026-08-15; фактический статус исполнения P1 (07C)
  при старте S3-09 перепроверяется.
- Состав/актуальность acceptance dataset (§7) — состояние бакета от 2026-08-15; перед dry-run
  ПЕРЕД enablement состав перепроверяется.

---

*Конец документа. S3-09 — определение post-enablement stage (FD-11 Retention Runtime): НЕ исполняется
до полного завершения S3-07 (GO + enablement + observation) и явного OK пользователя на каждый пакет
F1–F6; после F1–F4 — 07D re-audit секции G (ожидаемо G2/G3 PASS); F5 — после P1 (07C).*
