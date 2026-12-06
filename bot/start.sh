#!/bin/bash
# Запуск бота в фоне. Лог: data/bot.log, PID: data/bot.pid
cd "$(dirname "$0")" || exit 1
mkdir -p data входящие
if [ -f data/bot.pid ] && kill -0 "$(cat data/bot.pid)" 2>/dev/null; then
  echo "Бот уже запущен, PID $(cat data/bot.pid)"
  exit 0
fi
nohup python3 -u bot.py >> data/bot.log 2>&1 &
echo $! > data/bot.pid
echo "Бот запущен: PID $!, лог — data/bot.log"
echo "Остановить: ./stop.sh"
