#!/usr/bin/env python3
"""Бот «Диляра Зайнуллина» для мессенджера MAX.

Что делает: принимает сообщения от внешних людей и сразу пересылает их владельцу.
Ничего не отвечает от себя и не рассылает.

Запуск:
  MAX_BOT_TOKEN=<токен> MAX_OWNER_ID=<id владельца> python3 max_bot.py

Токен берётся у @MasterBot в MAX (команда «Создать бота»), имя бота — «Диляра Зайнуллина».
API: https://botapi.max.ru (long polling /updates).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request

BASE = "https://botapi.max.ru"
TOKEN = os.environ.get("MAX_BOT_TOKEN", "").strip()
OWNER = int(os.environ.get("MAX_OWNER_ID", "0") or 0)
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "max_state.json")


def api(method: str, path: str, params: dict | None = None, body: dict | None = None) -> dict:
    query = dict(params or {})
    query["access_token"] = TOKEN
    url = f"{BASE}{path}?{urllib.parse.urlencode(query)}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read().decode("utf-8", "ignore")
    return json.loads(raw) if raw.strip() else {}


def send(chat_id: int, text: str) -> None:
    try:
        api("POST", "/messages", {"chat_id": chat_id}, {"text": text})
    except Exception as exc:
        print(f"[max] send {chat_id}: {exc}")


def load_marker() -> int | None:
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f).get("marker")
    except Exception:
        return None


def save_marker(marker) -> None:
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump({"marker": marker}, f)


def relay(update: dict) -> None:
    msg = update.get("message") or {}
    sender = msg.get("sender") or {}
    if not sender or sender.get("is_bot"):
        return
    user_id = sender.get("user_id") or sender.get("id")
    name = " ".join(x for x in (sender.get("name"), sender.get("username")) if x) or f"id {user_id}"
    text = (msg.get("body") or {}).get("text") or ""
    if OWNER and user_id == OWNER:
        return
    if OWNER:
        send(OWNER, f"📩 Сообщение боту MAX\nОт: {name} (id {user_id})\n\n{text[:3000]}")
    print(f"[max] relay from {user_id}: {text[:60]!r}")


def main() -> int:
    if not TOKEN:
        print("Нет MAX_BOT_TOKEN — создайте бота у @MasterBot и передайте токен.")
        return 2
    me = api("GET", "/me")
    print(f"[max] запущен: {me.get('name')} (@{me.get('username')}) id={me.get('user_id')}")
    marker = load_marker()
    while True:
        try:
            params = {"timeout": 30}
            if marker:
                params["marker"] = marker
            data = api("GET", "/updates", params)
            for upd in data.get("updates") or []:
                relay(upd)
            if data.get("marker"):
                marker = data["marker"]
                save_marker(marker)
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            print(f"[max] polling: {exc}")
            time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
