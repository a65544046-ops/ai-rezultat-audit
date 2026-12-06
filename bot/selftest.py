#!/usr/bin/env python3
"""Офлайн-проверка бота: даты, хранилище, поиск, форматирование. Без токена и сети."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone

from config import load
from kb import Knowledge
from store import Store
from texts import task_card, task_list
from timeparse import extract_deadline, human_when, parse_when
from tg import Telegram

BOT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BOT_DIR)
NOW = datetime(2026, 11, 16, 19, 27, tzinfo=timezone(timedelta(hours=3)))

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"  ✔ {name}")
    else:
        print(f"  ✘ {name} {detail}")
        failures.append(name)


print("1. Даты и время")
cases = [
    ("завтра в 15:00", datetime(2026, 11, 17, 15, 0, tzinfo=NOW.tzinfo)),
    ("через 2 часа", NOW + timedelta(hours=2)),
    ("20.11", datetime(2026, 11, 20, 18, 0, tzinfo=NOW.tzinfo)),
    ("20.11.2026 в 10:30", datetime(2026, 11, 20, 10, 30, tzinfo=NOW.tzinfo)),
    ("в 09:00", datetime(2026, 11, 17, 9, 0, tzinfo=NOW.tzinfo)),
    ("через 30 минут", NOW + timedelta(minutes=30)),
]
for text, expected in cases:
    got, rest = parse_when(text, NOW, default_hour=18)
    check(f"«{text}» → {expected:%d.%m %H:%M}", got == expected and rest == "", f"получилось {got} / остаток «{rest}»")

cleaned, due = extract_deadline("Сдать отчёт до 20.11", NOW)
check("«до 20.11» вырезан из текста", cleaned == "Сдать отчёт" and due is not None,
      f"текст «{cleaned}», срок {due}")
check("human_when для просрочки", "просрочено" in human_when(NOW - timedelta(hours=1), NOW))

print("2. Хранилище")
db_path = os.path.join(BOT_DIR, "data", "selftest.db")
if os.path.exists(db_path):
    os.remove(db_path)
store = Store(db_path)
store.touch_chat(-100123, "Тестовая группа", "supergroup")
task_id = store.add_task(-100123, "Проверить сверку НДС", "ivan", NOW + timedelta(days=1), "@lead", 1)
check("задача создана", store.task(task_id) is not None)
check("задача в списке", len(store.open_tasks(-100123)) == 1)
check("задача у исполнителя", len(store.tasks_for_person(-100123, "@ivan")) == 1)
store.complete_task(task_id)
check("задача закрыта", store.task(task_id)["status"] == "done")
check("сводка считает", store.stats(-100123)["open"] == 0)
rem_id = store.add_reminder(-100123, "Позвонить в банк", NOW + timedelta(minutes=5), "@lead")
check("напоминание создано", len(store.reminders(-100123)) == 1)
store.mark_reminder_sent(rem_id)
check("напоминание отправлено", len(store.due_reminders()) == 0)
store.add_document(-100123, 5, "fid", "акт.pdf", "ТГ-бот/входящие/акт.pdf", "", "@ivan", 2)
check("документ записан", len(store.recent_documents(-100123)) == 1)

print("3. База знаний")
kb = Knowledge(ROOT, []).build()
print(f"  фрагментов в индексе: {len(kb.chunks)}")
check("индекс не пуст", len(kb.chunks) > 10)
found = kb.search("НДС вычеты сверка", limit=3)
check("поиск «НДС вычеты сверка» что-то нашёл", len(found) > 0)
for score, chunk in found:
    print(f"    {score:.2f} · {chunk.source} — {chunk.header or 'без заголовка'}")

print("4. Форматирование")
row = store.task(task_id)
card = task_card(row, NOW)
check("карточка задачи содержит номер", f"#{task_id}" in card)
check("HTML экранируется", "<script>" not in task_card(
    {"id": 1, "text": "<script>", "assignee": None, "due_at": None, "status": "open"}, NOW))

print("5. Telegram-клиент (офлайн)")
body, ctype = Telegram._encode({"chat_id": 1, "text": "привет"}, None)
check("JSON-запрос собирается", json.loads(body.decode("utf-8"))["text"] == "привет")
body, ctype = Telegram._encode({"chat_id": 1}, {"document": ("a.txt", b"hi")})
check("multipart собирается", b"multipart/form-data" in ctype.encode() and b"hi" in body)

print("6. Конфигурация")
cfg = load(BOT_DIR)
check("пути настроены", cfg.db_path.endswith("bot.db") and cfg.inbox_dir.endswith("входящие"))
check(" токен читается из окружения или .env", isinstance(cfg.token, str))
check("расписание сводок", cfg.daily_at == (9, 30))

try:
    os.remove(db_path)
except OSError:
    pass

if failures:
    print(f"\nПРОВАЛЕНО: {len(failures)} — {', '.join(failures)}")
    sys.exit(1)
print("\nВсе проверки пройдены.")
