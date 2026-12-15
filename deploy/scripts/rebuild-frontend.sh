#!/usr/bin/env bash
# Пересборка фронтенда RealtorOS и перезапуск сервиса.
# Нужен, когда исходники изменились, а сервис отдаёт старый бандл:
# браузер получает прежний JS, и правки «не работают».
#
# Запуск:
#   bash deploy/scripts/rebuild-frontend.sh
#   bash deploy/scripts/rebuild-frontend.sh --fast   # без удаления .next
#
# Порт и целевой бэкенд можно переопределить:
#   FRONTEND_PORT=3000 BACKEND_ORIGIN=http://127.0.0.1:8090 bash deploy/scripts/rebuild-frontend.sh
#
# sudo не требуется: сервис поднят с Restart=always, поэтому достаточно
# завершить главный процесс — systemd перезапустит его сам.

set -euo pipefail

cd "$(dirname "$0")/../.."          # корень проекта
ROOT="$PWD"
FRONTEND="$ROOT/frontend"
PORT="${FRONTEND_PORT:-3000}"
BACKEND="${BACKEND_ORIGIN:-http://127.0.0.1:8090}"
FAST=0
[[ "${1:-}" == "--fast" ]] && FAST=1

if [[ ! -d "$FRONTEND" ]]; then
  echo "ОШИБКА: не найден каталог $FRONTEND" >&2
  exit 1
fi

echo "=== RealtorOS — пересборка фронтенда ==="
echo "Каталог: $FRONTEND"
echo "Бэкенд для rewrite: $BACKEND"
echo

# ── 1. Сборка ─────────────────────────────────────────────────────────────────
cd "$FRONTEND"
if [[ "$FAST" != "1" ]]; then
  echo "1/3  Чистый билд: удаляю старые артефакты…"
  rm -rf .next out dist
  rm -rf node_modules/.cache/next 2>/dev/null || true
else
  echo "1/3  Инкрементальный билд (--fast)…"
fi

echo "     npm run build…"
BACKEND_ORIGIN="$BACKEND" NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-}" \
  npm run build 2>&1 | tail -8
echo "     сборка завершена"
echo

# ── 2. Перезапуск сервиса ─────────────────────────────────────────────────────
echo "2/3  Перезапуск realtoros-frontend…"
if sudo -n systemctl restart realtoros-frontend 2>/dev/null; then
  echo "     перезапущен через systemctl (sudo)"
else
  OLD_PID="$(systemctl show realtoros-frontend -p MainPID --value 2>/dev/null || echo 0)"
  if [[ -n "$OLD_PID" && "$OLD_PID" != "0" ]]; then
    kill -9 "$OLD_PID" 2>/dev/null || true
    echo "     главный процесс $OLD_PID завершён, systemd поднимает новый (Restart=always)"
  else
    echo "     ⚠ не удалось определить PID сервиса — запустите: sudo systemctl restart realtoros-frontend" >&2
  fi
fi

for i in $(seq 40); do
  code="$(curl -s --noproxy '*' -m 3 -o /dev/null -w '%{http_code}' -L "http://127.0.0.1:${PORT}/" || true)"
  [[ "$code" == "200" ]] && break
  sleep 3
done
NEW_PID="$(systemctl show realtoros-frontend -p MainPID --value 2>/dev/null || echo '?')"
echo "     фронт отвечает: $code (pid $NEW_PID)"
echo

# ── 3. Проверка ───────────────────────────────────────────────────────────────
echo "3/3  Проверка экранов и свежести бандла:"
FAIL=0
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
  echo "ВНИМАНИЕ: не все страницы ответили 200 — смотрите: journalctl -u realtoros-frontend -n 50" >&2
  exit 1
fi
echo "Готово. Обязательно обновите страницу с Ctrl+Shift+R — иначе браузер отдаст старый бандл из кэша."
