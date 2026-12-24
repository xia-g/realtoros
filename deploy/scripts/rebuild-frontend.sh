#!/usr/bin/env bash
# Пересборка фронтенда RealtorOS и перезапуск бэкенда и фронтенда.
# Нужен, когда исходники изменились, а сервис отдаёт старый бандл:
# браузер получает прежний JS, и правки «не работают».
#
# Запуск:
#   bash deploy/scripts/rebuild-frontend.sh              # билд + рестарт API + рестарт фронта
#   bash deploy/scripts/rebuild-frontend.sh --fast       # без удаления .next
#   bash deploy/scripts/rebuild-frontend.sh --no-backend # не трогать API
#
# Порты и целевой бэкенд можно переопределить:
#   FRONTEND_PORT=3000 API_PORT=8090 BACKEND_ORIGIN=http://127.0.0.1:8090 bash deploy/scripts/rebuild-frontend.sh
#
# sudo не требуется: сервисы подняты с Restart=always, поэтому достаточно
# завершить главный процесс — systemd перезапустит его сам. Если sudo доступен
# без пароля, используется обычный systemctl restart.

set -euo pipefail

cd "$(dirname "$0")/../.."          # корень проекта
ROOT="$PWD"
FRONTEND="$ROOT/frontend"
PORT="${FRONTEND_PORT:-3000}"
API_PORT="${API_PORT:-8090}"
BACKEND="${BACKEND_ORIGIN:-http://127.0.0.1:${API_PORT}}"
FAST=0
RESTART_API=1
for arg in "$@"; do
  case "$arg" in
    --fast)       FAST=1 ;;
    --no-backend) RESTART_API=0 ;;
    *) echo "ОШИБКА: неизвестный ключ $arg" >&2; exit 2 ;;
  esac
done

if [[ ! -d "$FRONTEND" ]]; then
  echo "ОШИБКА: не найден каталог $FRONTEND" >&2
  exit 1
fi

# Перезапуск systemd-юнита без пароля: sudo -n, иначе kill -9 главного процесса.
restart_unit() {
  local unit="$1" pid
  if sudo -n systemctl restart "$unit" 2>/dev/null; then
    echo "     $unit перезапущен через systemctl (sudo)"
    return 0
  fi
  pid="$(systemctl show "$unit" -p MainPID --value 2>/dev/null || echo 0)"
  if [[ -n "$pid" && "$pid" != "0" ]]; then
    kill -9 "$pid" 2>/dev/null || true
    echo "     $unit: главный процесс $pid завершён, systemd поднимает новый (Restart=always)"
  else
    echo "     ⚠ $unit: не удалось определить PID — запустите: sudo systemctl restart $unit" >&2
    return 1
  fi
}

# Ожидание HTTP 200 по адресу.
wait_http_200() {
  local url="$1" tries="${2:-40}" code="000" i
  for ((i = 1; i <= tries; i++)); do
    code="$(curl -s --noproxy '*' -m 3 -o /dev/null -w '%{http_code}' -L "$url" || true)"
    [[ "$code" == "200" ]] && break
    sleep 3
  done
  printf '%s' "$code"
}

echo "=== RealtorOS — пересборка фронтенда и рестарт сервисов ==="
echo "Каталог: $FRONTEND"
echo "Бэкенд для rewrite: $BACKEND"
echo

FAIL=0

# ── 1. Перезапуск бэкенда (в начало, чтобы новые настройки подхватились до билда) ─
if [[ "$RESTART_API" == "1" ]]; then
  echo "1/4  Перезапуск realtoros-api…"
  restart_unit realtoros-api || true
  api_code="$(wait_http_200 "http://127.0.0.1:${API_PORT}/health")"
  api_pid="$(systemctl show realtoros-api -p MainPID --value 2>/dev/null || echo '?')"
  echo "     API отвечает: $api_code (pid $api_pid)"
  [[ "$api_code" == "200" ]] || { echo "     ⚠ бэкенд не поднялся, смотрите: journalctl -u realtoros-api -n 50" >&2; FAIL=1; }
else
  echo "1/4  Перезапуск realtoros-api пропущен (--no-backend)"
fi
echo

# ── 2. Сборка фронтенда ───────────────────────────────────────────────────────
cd "$FRONTEND"
if [[ "$FAST" != "1" ]]; then
  echo "2/4  Чистый билд: удаляю старые артефакты…"
  rm -rf .next out dist
  rm -rf node_modules/.cache/next 2>/dev/null || true
else
  echo "2/4  Инкрементальный билд (--fast)…"
fi

echo "     npm run build…"
BACKEND_ORIGIN="$BACKEND" NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-}" \
  npm run build 2>&1 | tail -8
echo "     сборка завершена"
echo

# ── 3. Перезапуск фронтенда ───────────────────────────────────────────────────
echo "3/4  Перезапуск realtoros-frontend…"
restart_unit realtoros-frontend || true
fe_code="$(wait_http_200 "http://127.0.0.1:${PORT}/")"
fe_pid="$(systemctl show realtoros-frontend -p MainPID --value 2>/dev/null || echo '?')"
echo "     фронт отвечает: $fe_code (pid $fe_pid)"
[[ "$fe_code" == "200" ]] || { echo "     ⚠ фронт не поднялся, смотрите: journalctl -u realtoros-frontend -n 50" >&2; FAIL=1; }
echo

# ── 4. Проверка ───────────────────────────────────────────────────────────────
echo "4/4  Проверка экранов и свежести бандла:"
for p in / /documents/ /deals/ /obligations/ /settings/ /imports/documents/; do
  c="$(curl -s --noproxy '*' -m 5 -o /dev/null -w '%{http_code}' -L "http://127.0.0.1:${PORT}${p}" || true)"
  printf "     %-22s %s\n" "$p" "$c"
  [[ "$c" == "200" ]] || FAIL=1
done

CHUNK="$(ls -t "$FRONTEND"/.next/static/chunks/app/imports/documents/*.js 2>/dev/null | head -1 || true)"
if [[ -n "$CHUNK" ]]; then
  echo
  echo "     бандл: $(basename "$CHUNK")  ($(date -r "$CHUNK" +%H:%M))"
fi

echo
if [[ "$FAIL" == "1" ]]; then
  echo "ВНИМАНИЕ: не всё поднялось — смотрите journalctl -u realtoros-api / -u realtoros-frontend -n 50" >&2
  exit 1
fi
echo "Готово. Обязательно обновите страницу с Ctrl+Shift+R — иначе браузер отдаст старый бандл из кэша."