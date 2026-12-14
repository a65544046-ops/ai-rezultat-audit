#!/bin/bash
# Собрать ОСВ и банк с Контура и отправить снимки на сервер.
# Нужны FIN_SERVER_URL и FIN_INGEST_TOKEN в окружении (или в launchd plist).
set -euo pipefail
cd "$(dirname "$0")/.."
URL="${FIN_SERVER_URL:-https://finance.example.ru}"
if [ -z "${FIN_INGEST_TOKEN:-}" ]; then
  echo "Нет FIN_INGEST_TOKEN" >&2
  exit 2
fi
python3 collector/kontur_osv.py
python3 collector/kontur_bank.py
python3 collector/push_to_server.py --url "$URL"
