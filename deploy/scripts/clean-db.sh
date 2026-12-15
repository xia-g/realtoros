#!/usr/bin/env bash
# Очистка рабочей базы RealtorOS: остаются только данные нашего ИП
# (организация, пользователи, реквизиты, настройки, справочники).
# Удаляются все бизнес-данные: сделки, документы, document_intake, клиенты,
# контрагенты, объекты, обязательства, проводки, аудит, outbox.
#
# Запуск:
#   bash deploy/scripts/clean-db.sh            # с дампом перед очисткой
#   bash deploy/scripts/clean-db.sh --no-dump  # без дампа
#
# Требуется: psql, pg_dump, права на запись в БД (учётка из .env).

set -euo pipefail

cd "$(dirname "$0")/../.."          # корень проекта
PROJECT_ROOT="$PWD"
SQL="deploy/scripts/clean-db-keep-company.sql"
BACKUP_DIR="${BACKUP_DIR:-/home/xiag/backups}"
STAMP="$(date +%Y%m%d-%H%M%S)"
DUMP=1

[[ "${1:-}" == "--no-dump" ]] && DUMP=0

if [[ ! -f .env ]]; then
  echo "ОШИБКА: не найден .env в $PROJECT_ROOT" >&2
  exit 1
fi
if [[ ! -f "$SQL" ]]; then
  echo "ОШИБКА: не найден $PROJECT_ROOT/$SQL" >&2
  exit 1
fi

env_val() {  # читает KEY=… из .env; пустая строка, если ключа нет (не роняет set -e)
  local key="$1" val
  val="$(grep -m1 "^${key}=" .env 2>/dev/null | cut -d= -f2- | tr -d '"'"'"'\r')" || val=""
  printf '%s' "$val"
}

DB_PASS="$(env_val DB_PASS)"
DB_USER="$(env_val DB_USER)"
DB_HOST="$(env_val DB_HOST)"
DB_PORT="$(env_val DB_PORT)"
DB_NAME="$(env_val DB_NAME)"

DB_USER="${DB_USER:-realtoros}"
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5432}"
DB_NAME="${DB_NAME:-realtoros}"
export PGPASSWORD="$DB_PASS"

DSN="postgresql://${DB_USER}@${DB_HOST}:${DB_PORT}/${DB_NAME}"

echo "База:   $DSN"
echo "Скрипт: $SQL"
echo

# ── 1. Дамп перед очисткой ────────────────────────────────────────────────────
if [[ "$DUMP" == "1" ]]; then
  mkdir -p "$BACKUP_DIR"
  DUMP_FILE="$BACKUP_DIR/realtoros-before-clean-$STAMP.dump"
  echo "1/3  Дамп перед очисткой → $DUMP_FILE"
  pg_dump -Fc -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -f "$DUMP_FILE"
  echo "     готово: $(du -h "$DUMP_FILE" | cut -f1)"
else
  echo "1/3  Дамп пропущен (--no-dump)"
fi
echo

# ── 2. Очистка ────────────────────────────────────────────────────────────────
echo "2/3  Очистка бизнес-данных…"
psql -X -q -v ON_ERROR_STOP=1 "$DSN" -f "$SQL" | tail -14
echo "     очистка выполнена"
echo

# ── 3. Проверка ───────────────────────────────────────────────────────────────
echo "3/3  Что осталось:"
psql -X -q -At "$DSN" -c "
  select 'компания:  '||name||' (ИНН '||coalesce(inn,'-')||')' from public.companies;
  select 'организация: '||name from app.organizations;
  select 'пользователь: '||email from public.users;
  select 'настроек:  '||count(*) from public.system_settings;
  select 'сделок:    '||count(*) from app.deals where deleted_at is null;
  select 'документов:'||count(*) from app.documents where deleted_at is null;
  select 'интейк:    '||count(*) from public.document_intake;
  select 'клиентов:  '||count(*) from app.clients where deleted_at is null;
  select 'объектов:  '||count(*) from app.properties;
"
echo
echo "Готово. Бизнес-данные удалены, данные ИП сохранены."
