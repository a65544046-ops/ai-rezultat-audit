#!/bin/bash
# Запуск бота в переднем плане (остановить — Ctrl+C).
cd "$(dirname "$0")" || exit 1
mkdir -p data входящие
python3 -u bot.py 2>&1 | tee -a data/bot.log
