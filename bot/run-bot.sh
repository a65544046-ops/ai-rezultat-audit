#!/bin/bash
cd "$HOME/rezultat-bot" || exit 1
export KB_SKIP=1
export PYTHONUNBUFFERED=1
exec /usr/bin/python3 -u bot.py
