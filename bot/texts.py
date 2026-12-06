"""Тексты и форматирование сообщений."""
from __future__ import annotations

import html
import re
from datetime import datetime

from store import parse_iso
from timeparse import human_when

BOT_NAME = "Диляра Зайнуллина"
BOT_ROLE = "помощник логиста"
BOT_TAGLINE = "Помощник логиста: счета, документы, заявки"


def esc(value) -> str:
    return html.escape(str(value or ""), quote=False)


def md_light(value: str) -> str:
    """Аккуратно превращает **жирный** и `код` из ответа ИИ в HTML."""
    text = html.escape(str(value or ""), quote=False)
    text = re.sub(r"(?m)^#{1,6}\s*(.+)$", r"<b>\1</b>", text)
    text = re.sub(r"(?m)^\s*[*-]\s+", "• ", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    return text


def cut(value: str, limit: int = 600) -> str:
    value = (value or "").strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


HELP = """<b>Диляра Зайнуллина</b> · помощник логиста

<b>Что я умею</b>

<b>Счета и договоры</b>
Пришлите счёт в тему «Счета на согласование» — разберу, запишу в учёт и покажу кнопки: согласовать или отклонить.
Проект договора — в тему «Договора»: проверю по чек-листу и покажу риски.
/invoices — последние счета
/payments — заявки на оплату
/ledger — выгрузить учёт в CSV

Проект и статью бот ищет в подписи к счёту и в сообщениях темы; если не распознал — предложит кнопки: Люгонг 0887, JCB 0611, JCB 0610, Люгонг 3758, Люгонг РСК 8236, АУП. Согласовать можно только с проектом и статьёй. После согласования создаётся заявка на оплату.

<b>Заявки на расход средств (ЗРС)</b>
/зрс — реестр заявок: галочки, итоги и предварительная экономика
/zrs_add — добавить заявку: контрагент; сумма; назначение; проект; статья; тип; срок
/registers — реестры на оплату в банке и их согласование
Из реестра собирается «Реестр на оплату» (РП): согласовали — можно платить в банке вручную.

<b>Задачи и сроки</b>
/task <i>текст</i> @кому до 20.11 — поставить задачу
/tasks — открытые задачи группы
/mine — мои задачи
/done 12 — закрыть задачу №12

<b>Напоминания</b>
/remind через 2 часа <i>текст</i> — напомнить
/reminders — ближайшие напоминания

<b>Документы</b>
Просто пришлите файл — сохраню в папку «входящие» с датой и автором.
/find <i>запрос</i> — найти файл в проекте
/docs — последние входящие

<b>Вопросы и сводки</b>
/ask <i>вопрос</i> — поиск по промтам и документам проекта
/summary — сводка по задачам сейчас

<b>Справочники и темы</b>
/project ЖК Береговой — добавить проект
/article Транспортные расходы — добавить статью
/topic Счета на согласование — назвать текущую тему

<b>Служебное</b>
/ai — статус подключения ИИ
/id — ID этого чата и темы (нужен для настройки)
/help — эта справка

<i>Даты понимаю так: «завтра в 15:00», «20.11», «через 3 дня», «до пятницы» не понимаю — лучше датой.</i>"""

WELCOME = """Привет! Я Диляра Зайнуллина, помощник логиста.

Разбираю счета, проверяю реквизиты, готовлю заявки на оплату и ищу документы по проекту. Работаю в теме «Счета на согласование».

Помогаю с задачами и сроками, сохраняю документы, ищу по базе знаний проекта и присылаю сводки.

/help — все команды.

Чтобы я видел файлы и сообщения в группе, администратор группы должен выдать мне права администратора или выключить приватность (@BotFather → /setprivacy → Disable).

Работаю по темам: счёт — в «Счета на согласование», договор — в «Договора». Если тема новая, назовите её командой /topic."""


def task_card(row, now: datetime, with_buttons: bool = True) -> str:
    lines = [f"<b>Задача #{row['id']}</b>", esc(cut(row["text"], 900))]
    if row["assignee"]:
        lines.append(f"Исполнитель: @{esc(row['assignee'])}")
    if row["due_at"]:
        due = parse_iso(row["due_at"])
        lines.append(f"Срок: {esc(human_when(due, now))}")
    else:
        lines.append("Срок: не задан")
    if row["status"] == "done":
        lines.append("Статус: ✅ выполнена")
    return "\n".join(lines)


def task_line(row, now: datetime) -> str:
    parts = [f"#{row['id']} — {esc(cut(row['text'], 140))}"]
    if row["assignee"]:
        parts.append(f"@{esc(row['assignee'])}")
    if row["due_at"]:
        due = parse_iso(row["due_at"])
        parts.append(esc(human_when(due, now)))
    return " · ".join(parts)


def task_list(rows, now: datetime, empty: str = "Открытых задач нет.") -> str:
    if not rows:
        return empty
    return "\n".join("• " + task_line(row, now) for row in rows)


def reminder_line(row, now: datetime) -> str:
    return f"#{row['id']} — {esc(cut(row['text'], 140))} · {esc(human_when(parse_iso(row['at']), now))}"
