#!/bin/bash
# Деплой платформы «Финансы ООО «Результат»» на VPS.
# Использование:
#   ./tools/deploy_platform.sh --dry-run   — показать, что изменится
#   ./tools/deploy_platform.sh             — выложить и пересобрать
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/Дашборд/app/"
KEY="$HOME/.ssh/rezultat-alfa/adminvps"
HOST="root@<SERVER_IP>"
DEST="/opt/finresultat/app/"
SITE="https://<SERVER_IP>.sslip.io"
DRY=""

if [ "${1:-}" = "--dry-run" ]; then DRY="--dry-run"; fi

if [ ! -r "$KEY" ]; then echo "ОШИБКА: нет ключа $KEY"; exit 1; fi

echo "== rsync $SRC -> $HOST:$DEST =="
rsync -az $DRY --delete \
  --exclude 'data' --exclude '.env' --exclude '.env.production' \
  --exclude '.venv' --exclude '__pycache__' --exclude '*.pyc' \
  --exclude 'tests' --exclude '*.db' --exclude '.admin-password' \
  -e "ssh -i $KEY -o BatchMode=yes" \
  "$SRC" "$HOST:$DEST"

if [ -n "$DRY" ]; then echo "== dry-run: пересборка пропущена =="; exit 0; fi

echo "== пересборка контейнера =="
ssh -i "$KEY" -o BatchMode=yes "$HOST" \
  'cd /opt/finresultat/deploy && docker compose up -d --build 2>&1 | tail -5'

echo "== ожидание healthcheck =="
for i in $(seq 1 20); do
  if curl -fsS -m 5 "$SITE/healthz" >/dev/null 2>&1; then
    echo "OK: $SITE/healthz отвечает"
    curl -sS -m 5 "$SITE/healthz"; echo
    exit 0
  fi
  sleep 3
done
echo "ВНИМАНИЕ: healthcheck не ответил за минуту — проверьте docker compose logs"
exit 1
