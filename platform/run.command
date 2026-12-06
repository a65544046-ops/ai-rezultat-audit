#!/bin/bash
# Запуск приложения «Финансы ООО «Результат»».
# Двойной клик в Finder или: ./run.command
set -e
cd "$(dirname "$0")"
PORT="${PORT:-8000}"

if curl -s --max-time 2 "http://127.0.0.1:${PORT}/login" >/dev/null 2>&1; then
  echo "Приложение уже запущено: http://127.0.0.1:${PORT}/"
  if [ "$(uname)" = "Darwin" ]; then open "http://127.0.0.1:${PORT}/" >/dev/null 2>&1 || true; fi
  exit 0
fi

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo "Создан app/.env — при необходимости добавьте AI_API_KEY."
fi

if [ "$(uname)" = "Darwin" ]; then
  DEFAULT_VENV="$HOME/Library/Application Support/FinResultat/venv"
  PYTHON_BIN="${PYTHON_BIN:-/usr/bin/python3}"
else
  DEFAULT_VENV="$HOME/.local/share/finresultat/venv"
  PYTHON_BIN="${PYTHON_BIN:-python3}"
fi
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="$(command -v python3 || true)"
fi
if [ -z "$PYTHON_BIN" ] || [ ! -x "$PYTHON_BIN" ]; then
  echo "Не найден python3. Установите Python 3.9+ или задайте PYTHON_BIN."
  exit 1
fi
VENV="${FIN_VENV:-$DEFAULT_VENV}"

if [ ! -x "$VENV/bin/python" ]; then
  echo "Создаю окружение: $VENV"
  mkdir -p "$(dirname "$VENV")"
  "$PYTHON_BIN" -m venv "$VENV"
  "$VENV/bin/pip" install -q --upgrade pip
  "$VENV/bin/pip" install -q -r requirements.txt
fi

cd ..
if [ "$(uname)" = "Darwin" ]; then
  LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)"
else
  LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
fi
echo ""
echo "  Финансы ООО «Результат»"
echo "  Локально:  http://127.0.0.1:${PORT}/"
if [ -n "$LAN_IP" ]; then
  echo "  В сети:    http://${LAN_IP}:${PORT}/"
fi
echo "  Остановить: Ctrl+C"
echo ""

if [ "$(uname)" = "Darwin" ]; then
  ( sleep 2; open "http://127.0.0.1:${PORT}/" >/dev/null 2>&1 || true ) &
fi
exec "$VENV/bin/python" -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT"
