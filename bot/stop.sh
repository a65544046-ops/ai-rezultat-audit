#!/bin/bash
# Остановка фонового бота.
cd "$(dirname "$0")" || exit 1
if [ ! -f data/bot.pid ]; then
  echo "PID-файл не найден — возможно, бот не запущен."
  exit 0
fi
PID=$(cat data/bot.pid)
if kill -0 "$PID" 2>/dev/null; then
  kill "$PID"
  sleep 1
  kill -0 "$PID" 2>/dev/null && kill -9 "$PID"
  echo "Бот остановлен (PID $PID)"
else
  echo "Процесс $PID уже не работает."
fi
rm -f data/bot.pid
