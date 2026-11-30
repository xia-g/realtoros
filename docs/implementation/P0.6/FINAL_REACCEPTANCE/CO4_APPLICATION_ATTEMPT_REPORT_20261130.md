# CO-4 — ветка B §3.1–3.3 применена в dev-кластере. Пакет для Antigravity review

Дата: 2026-11-30. База: `d578cdf` + незакоммиченные изменения ветки A
(`postgres_publisher.py`, `canonical_outbox_repository.py`,
`test_outbox_publisher.py`) + новый `091_outbox_definer_failure_path.sql`.

Решение Owner от 2026-11-30 (второе, уточняющее): `outbox_definer` с
BYPASSRLS **разрешён**, исправленное тело `mark_failed` **разрешено**,
удаление 4-аргументного `mark_published` **разрешено**, §3.4 — не разрешено,
production — не затрагивать. Это отдельное разрешение на dev-инфраструктуру,
не отмена общего DDL/RLS freeze.

## Что применено

`backend/migrations/ddl/091_outbox_definer_failure_path.sql` (новый, идемпотентный):

- §3.1 — роль `outbox_definer` `NOLOGIN NOINHERIT BYPASSRLS`;
  `GRANT USAGE ON SCHEMA outbox`, `SELECT, UPDATE ON outbox.outbox_events`,
  `INSERT ON outbox.outbox_dead_letter` (необходимый минимум для definer-пути);
  `claim_batch(int,int)` OWNER → `outbox_definer`.
- §3.2 — `outbox.mark_failed(uuid, timestamptz, uuid, text, text, int, timestamptz)`,
  тело проверено на frozen DDL: retry реармит `PENDING` с `next_attempt_at`,
  DEAD_LETTER не обнуляет `next_attempt_at` (NOT NULL без DEFAULT), пишет
  `dead_letter_reason='MAX_ATTEMPTS'` (по `ck_outbox_dead_letter_reason`) и
  `total_attempts`.
- §3.3 — `outbox.mark_published(uuid, timestamptz, text, text, uuid)` —
  тенант-барьер в WHERE, без тенанта → `22023`, чужая строка → `P0002`.
  Старая 4-аргументная перегрузка удалена (`DROP FUNCTION IF EXISTS ...`),
  зависимость проверена: вызовов не осталось.
- Все три функции `SECURITY DEFINER`, `SET search_path = pg_catalog, pg_temp`.
- Границы соблюдены: только эта роль, две функции, один GRANT INSERT;
  SUPERUSER/BYPASSRLS-приложению не выдаются; worker-код полномочий не получил;
  canonical bootstrap и другие политики не менялись.

## Изменения в коде ветки A (синхронизация с новыми функциями)

- `backend/platform/database/postgres_publisher.py`
  - `mark_published` — вызывает 5-аргументную функцию, передаёт тенант из claim.
  - `mark_failed` — перед вызовом доказывает владение строкой
    (SELECT с `tenant_id` и `status='PROCESSING'`, иначе
    `OutboxEventNotVisibleError`), читает attempts по тенанту, считает
    `new_attempts` и backoff, вызывает `mark_failed` с `PENDING` или
    `DEAD_LETTER` при `new_attempts >= MAX_ATTEMPTS`; backoff остался
    расчетом издателя (`calculate_backoff`).
- `tests/integration/database/test_outbox_publisher.py` — fault-injection
  сессия в `test_mark_failed_update_error_propagates_and_writes_nothing`
  теперь перехватывает и вызов `outbox.mark_failed` (сам UPDATE переехал в
  функцию). Утверждения теста не менялись.

## Приёмка (всё выполнено в этой задаче)

Матрица 12 сценариев на одноразовой БД из canonical bootstrap, владелец
функций `outbox_definer`:

| # | Сценарий | Результат |
|---|---|---|
| P0 | `claim_batch` под BYPASSRLS-definer | 2 из 2 |
| P1 | `mark_published` верный тенант | PUBLISHED, published_at проставлен |
| P2 | `mark_failed` retry | PENDING, attempts=2, backoff соблюдён |
| P3 | `mark_failed` DEAD_LETTER | статус, attempts=5, DLQ MAX_ATTEMPTS/5, reclaim 0 |
| N1 | `mark_published` чужой тенант | P0002, статус не изменён |
| N2 | `mark_published` NULL тенант | 22023 |
| N3 | `mark_published` нет события | P0002 |
| N5 | `mark_failed` чужой тенант | P0002, статус PROCESSING |
| N6 | `mark_failed` NULL тенант | 22023 |
| N7 | `mark_failed` неверный статус | 22023 |
| N8 | повторный DEAD_LETTER | P0002, дубля в DLQ нет |
| N9 | межтенантный доступ | P0002, чужая строка PROCESSING |
| — | старая перегрузка `mark_published(uuid,timestamptz,text,text)` | не существует, вызов без тенанта невозможен |

CO-6 на той же одноразовой БД (`canonical_schema_bootstrap.sql`, EXIT=0,
0 ошибок; `realtoros_rls` NOBYPASSRLS; гранты на прикладные схемы):

- Режим 1 (`DATABASE_URL` привилегированный, `REALTOROS_RLS_DSN` = realtoros_rls):
  **156 passed**.
- Режим 2 (оба DSN = realtoros_rls): **154 passed, 2 skipped**
  (два механизм-теста с привилегированной сессией; в режиме 1 проходят).

Атрибуты роли после применения: `outbox_definer` `super=f bypass=t login=f inherit=f`;
владельцы всех трёх функций — `outbox_definer`; перегрузок `mark_published` — одна.
Повторный запуск 091 — идемпотентный (второй прогон без ошибок).

## Вопросы для Antigravity

1. Достаточно ли гарда `status='PROCESSING'` в UPDATE + `rowcount=1` для
   идемпотентности DLQ, или нужен явный уникальный ключ по
   `(event_id, occurred_at)` в `outbox.outbox_dead_letter`?
2. Остаётся ли `p_tenant_id` защитой при компрометации worker'а, если он
   приходит параметром от вызывающего (запись возможна только своего тенанта,
   но значение выбирает код)?
3. Не создаёт ли перевод владения `claim_batch` на `outbox_definer` регрессий
   для `fn_ensure_partitions` / `fn_retire_*`, оставшихся у `postgres`?
4. Издатель теперь дважды читает строку перед записью (владение + attempts).
   Приемлемо ли для объёмов claim_batch, или стоит вернуть это в функцию
   (отдельное решение — вне §3.1–3.3)?

Ограничения: применено и проверено только в dev-кластере; на production
изменения не переносятся до отдельного решения Owner.
