#!/usr/bin/env python3
"""Отправка платежа на согласование через штатный модуль бота (кнопки + заявки).

Использование: python3 tools/send_payment_approval.py <json-файл карточки>
Карточка: {"amount": 200858.28, "counterparty": "...", "purpose": "...",
           "kbk": "...", "project": "...", "article": "...", "items": [{"name","amount","article"}]}
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOT_DIR = os.path.join(ROOT, "ТГ-бот")
sys.path.insert(0, BOT_DIR)
os.chdir(BOT_DIR)

from bot import Bot  # noqa: E402


def main() -> None:
    path = os.path.abspath(os.path.join(ROOT, sys.argv[1]) if not os.path.isabs(sys.argv[1]) else sys.argv[1])
    with open(path, encoding="utf-8") as f:
        card = json.load(f)

    env = {}
    with open(os.path.join(BOT_DIR, ".env"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k] = v
    chat_id = int(env["OWNER_CHAT_ID"])

    bot = Bot()
    ok = bot._send_payment_approval(chat_id, None, card, created_by="AI-ассистент")
    print("sent:", ok)


if __name__ == "__main__":
    main()
