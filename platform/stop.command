#!/bin/bash
# Останавливает локальный сервер приложения и временный туннель.
pkill -f "uvicorn app.main:app" 2>/dev/null || true
pkill -f "cloudflared tunnel --url http://127.0.0.1:8000" 2>/dev/null || true
echo "Остановлено."
