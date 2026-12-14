#!/bin/bash
# Ежечасное обновление: Контур (Chrome CDP) -> локальный снимок -> VPS по SSH.
set -euo pipefail

ROOT="<PROJECT_DIR>/ /Дашборд"
DATA_DIR="${FIN_DATA_DIR:-$HOME/Library/Application Support/FinResultat/data}"
LOG_DIR="$HOME/Library/Logs/FinResultat"
LOG="$LOG_DIR/hourly.log"
KEY="$HOME/.ssh/rezultat-alfa/adminvps"
HOST="root@<SERVER_IP>"
SITE="https://<SERVER_IP>.sslip.io"
LOCK="/tmp/finresultat-hourly.lock"
PAYLOAD="/tmp/finresultat-hourly-push.json"

mkdir -p "$DATA_DIR" "$LOG_DIR"
exec >>"$LOG" 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S %Z') start ==="
if [ -f "$LOG" ] && [ "$(stat -f%z "$LOG" 2>/dev/null || echo 0)" -gt 5242880 ]; then
  mv "$LOG" "$LOG.1"
fi
if ! mkdir "$LOCK" 2>/dev/null; then
  echo "уже выполняется, пропуск"; exit 0
fi
trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT

if ! curl -sS --max-time 5 http://127.0.0.1:9224/json/version >/dev/null; then
  echo "ОШИБКА: Chrome с remote debugging 9224 не запущен"; exit 1
fi
if [ ! -r "$KEY" ]; then
  echo "ОШИБКА: нет SSH-ключа $KEY"; exit 1
fi

cd "$ROOT"
/usr/bin/python3 collector/kontur_osv.py --out-dir "$DATA_DIR"
/usr/bin/python3 collector/kontur_bank.py --out-dir "$DATA_DIR"

/usr/bin/python3 - "$DATA_DIR" "$PAYLOAD" <<'PY'
import json, sys
from pathlib import Path
data_dir, payload_path = Path(sys.argv[1]), Path(sys.argv[2])
names = ["osv.json", "osv-raw.json", "context.json", "documents.json", "creditors.json", "loans.json", "bank_operations.json"]
files = {}
for name in names:
    path = data_dir / name
    if path.exists():
        files[name] = json.loads(path.read_text(encoding="utf-8"))
if not files:
    raise SystemExit("нет файлов для отправки")
payload_path.write_text(json.dumps({"files": files}, ensure_ascii=False), encoding="utf-8")
print("payload:", len(files), "файлов")
PY

scp -q -i "$KEY" -o BatchMode=yes -o ConnectTimeout=15 "$PAYLOAD" "$HOST:/tmp/finresultat-hourly-push.json"
ssh -i "$KEY" -o BatchMode=yes -o ConnectTimeout=15 "$HOST" \
  'TOKEN=$(cat /root/finresultat-ingest-token.txt); curl -sS --max-time 60 -H "Content-Type: application/json" -H "X-Ingest-Token: $TOKEN" --data-binary @/tmp/finresultat-hourly-push.json https://<SERVER_IP>.sslip.io/api/ingest'
echo
echo "=== $(date '+%Y-%m-%d %H:%M:%S %Z') ok ==="
