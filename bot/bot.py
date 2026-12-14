#!/usr/bin/env python3
"""Рабочий Telegram-бот группы «РЕЗУЛЬТАТ ООО».

Темы форума, счета с согласованием, учёт, разбор договоров, задачи,
напоминания, документы и база знаний.

Запуск: ./start.sh   (или python3 bot.py)
Настройки: файл .env рядом с этим файлом.
"""
from __future__ import annotations

import glob
import html
import json
import os
import re
import signal
import subprocess
import sys
import checklist
import payroll
import platform_sync
import sales
import threading
import time
import traceback
from datetime import datetime, timedelta

from config import load, local_now
from docread import (ARTICLE_PREFERRED, PROJECT_NAMES, extract_text, guess_article,
                     is_junk_line, looks_like_contract, looks_like_invoice, money,
                     parse_article_field, parse_contract, parse_invoice, parse_project)
from kb import Chunk, Knowledge, llm_answer, llm_chat
from scheduler import Scheduler, describe_schedule
from sheets import push_row, row_for, write_csv
from store import Store, parse_iso
from texts import (BOT_NAME, BOT_ROLE, BOT_TAGLINE, HELP, WELCOME, cut, esc, md_light,
                   reminder_line, task_card, task_list)
from timeparse import extract_deadline, human_when, parse_when
from tg import Telegram, TelegramError
from mailer import fetch as mail_fetch
from websearch import ask as web_ask

ALIASES = {
    "start": "start", "начало": "start", "старт": "start",
    "help": "help", "помощь": "help", "справка": "help",
    "id": "id", "чат": "id",
    "task": "task", "задача": "task",
    "tasks": "tasks", "задачи": "tasks",
    "mine": "mine", "мои": "mine",
    "done": "done", "готово": "done", "выполнено": "done",
    "del": "del", "удалить": "del", "отмена": "del",
    "remind": "remind", "напомнить": "remind", "напоминание": "remind",
    "reminders": "reminders", "напоминания": "reminders",
    "ask": "ask", "вопрос": "ask", "спроси": "ask",
    "find": "find", "файл": "find", "найти": "find",
    "docs": "docs", "документы": "docs", "входящие": "docs",
    "summary": "summary", "сводка": "summary",
    "invoices": "invoices", "счета": "invoices", "счёт": "invoices",
    "ledger": "ledger", "учет": "ledger", "учёт": "ledger",
    "project": "project", "проект": "project",
    "article": "article", "статья": "article",
    "topic": "topic", "тема": "topic",
    "payments": "payments", "заявки": "payments", "оплаты": "payments",
    "ai": "ai", "ии": "ai", "нейросеть": "ai",
    "web": "web", "поиск": "web", "интернет": "web",
    "news": "news", "новости": "news",
    "mail": "mail", "почта": "mail",
    "mail_topic": "mail_topic", "тема_почта": "mail_topic",
    "sales": "sales", "реализация": "sales", "продажи": "sales",
    "sales_here": "sales_here", "реализация_здесь": "sales_here",
    "payroll": "payroll", "зарплата": "payroll", "выплаты": "payroll",
    "payroll_here": "payroll_here", "зарплата_здесь": "payroll_here",
    "checklist": "checklist", "чеклист": "checklist", "долги": "checklist",
    "buh_here": "buh_here", "отчетность_здесь": "buh_here",
    "zrs": "zrs", "зрс": "zrs", "заявки_расход": "zrs", "реестр_заявок": "zrs",
    "zrs_add": "zrs_add", "зрс_добавить": "zrs_add",
    "registers": "registers", "реестры": "registers", "реестр_оплаты": "registers",
}

COMMANDS = [
    {"command": "invoices", "description": "Последние счета"},
    {"command": "payments", "description": "Заявки на оплату"},
    {"command": "zrs", "description": "Реестр заявок на расход средств"},
    {"command": "zrs_add", "description": "Добавить заявку на расход"},
    {"command": "registers", "description": "Реестры на оплату в банке"},
    {"command": "ai", "description": "Статус ИИ"},
    {"command": "web", "description": "Поиск в интернете"},
    {"command": "news", "description": "Свежие документы ФНС"},
    {"command": "mail", "description": "Почта: статус и проверка"},
    {"command": "sales", "description": "Сводка по реализации"},
    {"command": "payroll", "description": "Аванс и зарплата: сроки"},
    {"command": "checklist", "description": "Долги по чек-листу"},
    {"command": "monitor", "description": "Заявки на технику из каналов"},
    {"command": "ledger", "description": "Выгрузить учёт в CSV"},
    {"command": "task", "description": "Поставить задачу со сроком"},
    {"command": "tasks", "description": "Открытые задачи группы"},
    {"command": "mine", "description": "Мои задачи"},
    {"command": "done", "description": "Закрыть задачу по номеру"},
    {"command": "remind", "description": "Напомнить о чём-то"},
    {"command": "reminders", "description": "Ближайшие напоминания"},
    {"command": "ask", "description": "Ответ по базе знаний проекта"},
    {"command": "find", "description": "Найти файл в проекте"},
    {"command": "docs", "description": "Последние входящие документы"},
    {"command": "summary", "description": "Сводка по задачам"},
    {"command": "project", "description": "Добавить проект в справочник"},
    {"command": "article", "description": "Добавить статью расходов"},
    {"command": "topic", "description": "Назвать текущую тему"},
    {"command": "id", "description": "ID этого чата"},
    {"command": "help", "description": "Справка"},
]

USAGE = {
    "task": "Как поставить задачу:\n/task Подготовить сводку @ivan до 20.11 в 18:00",
    "done": "Укажите номер задачи: /done 12",
    "del": "Укажите номер задачи: /del 12",
    "remind": "Как напомнить:\n/remind через 2 часа позвонить в банк\n/remind завтра в 10:00 планёрка",
    "ask": "Задайте вопрос: /ask как считается НДС за квартал",
    "find": "Что искать? Например: /find сверка НДС, /find счета за вчера, /find договор за месяц",
    "project": "Добавить проект: /project ЖК Береговой",
    "article": "Добавить статью: /article Транспортные расходы",
    "topic": "Назвать тему: /topic Счета на согласование",
    "zrs": "Реестр заявок на расход средств: /zrs",
    "registers": "Реестры на оплату в банке: /registers",
}

MONITOR_RE = re.compile(r"(автокран\D{0,10}32|32\s*(?:т|тонн)|экскаватор[\s-]*погрузчик|jcb\s*(?:3cx|4cx)|кран\D{0,5}32)", re.I)
SAFE = re.compile(r"[^\w\-.() ]+", re.UNICODE)

TOPIC_WORDS = [
    ("invoices", ["счет", "счёт", "оплат"]),
    ("contracts", ["договор"]),
    ("waybills", ["путев", "путев"]),
    ("reports", ["отчет", "отчёт", "бухгалтер"]),
    ("payroll", ["зарплат", "кадр"]),
    ("sales", ["реализац", "продаж"]),
    ("tech", ["техник"]),
]

TOPIC_NAMES = {"invoices": "Счета на согласование", "contracts": "Договора"}

STATUS_EMOJI = {"pending": "🟡", "approved": "🟢", "rejected": "🔴"}

# Заявки на расход средств (ЗРС) и реестры на оплату
ZRS_KIND_LABELS = {"prepayment": "Предоплата", "deferred": "Отсрочка",
                   "tax": "Налог", "salary": "Зарплата"}
ZRS_KIND_ALIASES = {
    "предоплата": "prepayment", "предоплатой": "prepayment", "аванс": "prepayment",
    "prepayment": "prepayment",
    "отсрочка": "deferred", "отсрочкой": "deferred", "постоплата": "deferred",
    "deferred": "deferred",
    "налог": "tax", "налоги": "tax", "tax": "tax",
    "зарплата": "salary", "salary": "salary", "аванс зарплаты": "salary",
}
ZRS_STATUS_EMOJI = {"new": "⚪", "selected": "🔵", "in_register": "📋",
                    "paid": "💰", "rejected": "🔴"}
ZRS_REGISTER_EMOJI = {"pending": "🟡", "approved": "🟢", "rejected": "🔴", "paid": "💰"}
ZRS_REGISTER_LABELS = {"pending": "на согласовании", "approved": "согласован",
                       "rejected": "отклонён", "paid": "оплачен"}
ZRS_COMMANDS = {"zrs", "zrs_add", "registers"}
ZRS_CALLBACKS = {"zt", "za", "zc", "zr", "zn", "ru", "rv", "ra", "rr", "rp"}
ZRS_LIMIT = 15
ZRS_TEMPLATE = (
    "Формат строки (через «;»):\n"
    "<code>контрагент; сумма; назначение; проект; статья; тип; срок; ИНН</code>\n\n"
    "Пример:\n"
    "<code>ООО «Ромашка»; 15000; запчасти по счёту 118; АУП; Запчасти; "
    "предоплата; 25.11.2026; 7701234567</code>\n\n"
    "Тип: предоплата, отсрочка, налог, зарплата. Назначение, тип, срок и ИНН "
    "можно не указывать — тогда они останутся пустыми."
)

PAYMENT_TRIGGERS = ("платёж к подписанию", "платеж к подписанию")


def _amount(text: str) -> float:
    cleaned = re.sub(r"[^0-9,.\-]", "", text or "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def _item_article(name: str, fallback: str = "ЕНП") -> str:
    n = (name or "").upper()
    if "НДФЛ" in n:
        return "НДФЛ"
    if "НДС" in n:
        return "НДС"
    if "ВЗНОС" in n or "СТРАХОВ" in n:
        return "Взносы"
    if "ПРИБЫЛ" in n:
        return "Налог на прибыль"
    if "ПЕН" in n or "НЕДОИМ" in n:
        return "ЕНП"
    return fallback


def parse_payment_card(raw: str) -> dict | None:
    """Разбирает карточку платежа из ответа AI в структуру для кнопок."""
    if not raw or not any(x in raw.lower() for x in PAYMENT_TRIGGERS):
        return None
    text = re.sub(r"<[^>]+>", " ", raw).replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    amount_m = re.search(r"(\d{1,3}(?:[ ]\d{3})*(?:[,.]\d{1,2})?)\s*₽", text)
    total = _amount(amount_m.group(1)) if amount_m else 0.0
    counterparty = ""
    m = re.search(r"Получатель:\s*([^\n]+)", text, re.I)
    if m:
        counterparty = m.group(1).strip()
    purpose = ""
    m = re.search(r"Назначение:\s*([^\n]+)", text, re.I)
    if m:
        purpose = m.group(1).strip()
    if not purpose:
        m = re.search(r"₽\s*[—-]\s*([^\n]+)", text)
        if m:
            purpose = m.group(1).strip()
    kbk = ""
    m = re.search(r"КБК\s*([0-9 ]{10,})", text)
    if m:
        kbk = m.group(1).strip()
    project = ""
    m = re.search(r"проект[:\s]+([^\n·]+)", text, re.I)
    if m:
        project = m.group(1).strip(" .;")
    article = ""
    m = re.search(r"статья[:\s]+([^\n·]+)", text, re.I)
    if m:
        article = m.group(1).strip(" .;")
    if re.search(r"налог|фнс|енп", project, re.I):
        project = "АУП"
    if not project:
        project = "АУП" if re.search(r"налог|фнс|енп", text, re.I) else "уточнить"
    items: list[dict] = []
    m = re.search(r"Что входит:\s*(.+?)(?:\n\s*\n|Черновик|Согласовано|Подтвердите|$)", text, re.I | re.S)
    if m:
        chunk = re.sub(r"\s+", " ", m.group(1)).strip(" .")
        for part in re.split(r"\s*\+\s*", chunk):
            part = part.strip(" .;")
            if not part:
                continue
            mm = re.match(r"^(.+?)\s+(\d{1,3}(?:[ ]\d{3})*(?:[,.]\d{1,2})?)\s*$", part)
            if mm:
                name = mm.group(1).strip()
                val = _amount(mm.group(2))
                items.append({"name": name, "amount": val, "article": _item_article(name, article or "ЕНП")})
            else:
                items.append({"name": part, "amount": 0.0, "article": _item_article(part, article or "ЕНП")})
    if not items and total > 0:
        items = [{"name": purpose or "Платёж", "amount": total, "article": article or "ЕНП"}]
    if not total:
        total = round(sum(float(x.get("amount") or 0) for x in items), 2)
    if not article:
        article = items[0].get("article", "ЕНП") if items else "ЕНП"
    return {
        "amount": round(total, 2), "counterparty": counterparty, "purpose": purpose or "Платёж",
        "kbk": kbk, "project": project, "article": article, "items": items,
    }


class Bot:
    def __init__(self, token_override: str | None = None):
        self.config = load()
        if token_override:
            self.config.token = token_override
        if not self.config.token:
            print("BOT_TOKEN не задан. Откройте .env рядом с bot.py и впишите токен от @BotFather.")
            sys.exit(1)
        self.tg = Telegram(self.config.token)
        self.store = Store(self.config.db_path)
        self.store.add_ref("project", "АУП")
        for project in PROJECT_NAMES:
            self.store.add_ref("project", project)
        for article in ("ЕНП", "НДС", "НДФЛ", "Взносы", "Зарплата", "ГСМ", "Лизинг", "Ремонт",
                        "Запчасти", "Прочее", *ARTICLE_PREFERRED):
            self.store.add_ref("article", article)
        if not self.config.allowed_chat_ids:
            bound = self.store.get_kv("bound_chat")
            if bound and bound.isdigit():
                self.config.allowed_chat_ids.add(int(bound))
        self.kb = Knowledge(self.config.root_dir, self.config.extra_kb_dirs)
        self.username = ""
        self.running = True
        self.scheduler = Scheduler(self.tg, self.store, self.config, self.build_digest,
                                   kb_refresher=self.refresh_knowledge,
                                   mail_digest=self.send_mail_digest,
                                   sales_digest=self.send_sales_digest,
                                   payroll_digest=self.send_payroll_reminders,
                                   checklist_digest=self.send_checklist_digest)
        signal.signal(signal.SIGTERM, self._on_signal)
        signal.signal(signal.SIGINT, self._on_signal)

    def _on_signal(self, *_args):
        self.running = False

    def now(self) -> datetime:
        return local_now(self.config.tz_name)

    # ---------- запуск ----------

    def run(self) -> None:
        me = self.tg.get_me()
        self.username = me.get("username", "")
        print(f"[bot] запущен: @{self.username} ({me.get('id')}) в {self.config.tz_name}")
        try:
            self.tg.set_my_commands(COMMANDS)
        except TelegramError as exc:
            print(f"[bot] не удалось обновить меню команд: {exc}")
        if self.config.profile_sync:
            threading.Thread(target=self._setup_profile, daemon=True).start()
        if os.environ.get("KB_SKIP") == "1":
            print("[bot] индекс пропущен (KB_SKIP=1)")
        else:
            print("[bot] строю индекс базы знаний…")
            self.kb.build()
            print(f"[bot] в индексе {len(self.kb.chunks)} фрагментов; сводки: {describe_schedule(self.config)}")
        self.scheduler.start()

        offset = self.store.get_kv("offset")
        offset = int(offset) + 1 if offset else None
        while self.running:
            try:
                updates = self.tg.get_updates(offset, timeout=20)
            except TelegramError as exc:
                print(f"[bot] getUpdates: {exc}; пауза 5 с")
                time.sleep(5)
                continue
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    self.dispatch(update)
                except Exception:
                    traceback.print_exc()
                    self._report_failure(update)
            if updates:
                self.store.set_kv("offset", str(offset - 1))
        print("[bot] остановлен")

    def _setup_profile(self) -> None:
        try:
            self.tg.call("setMyName", {"name": BOT_NAME}, timeout=15)
            self.tg.call("setMyShortDescription", {"short_description": BOT_TAGLINE}, timeout=15)
            self.tg.call("setMyDescription", {"description":
                "Диляра Зайнуллина — помощник логиста ООО «Результат». "
                "Разбираю счета, проверяю реквизиты, готовлю заявки на оплату, ищу документы."},
                timeout=15)
            print(f"[bot] профиль: {BOT_NAME} · {BOT_ROLE}")
        except TelegramError as exc:
            print(f"[bot] профиль не обновлён: {exc}")

    def _report_failure(self, update: dict) -> None:
        message = update.get("message") or (update.get("callback_query") or {}).get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        if chat_id:
            try:
                self.send(chat_id, "⚠️ Что-то пошло не так. Попробуйте ещё раз или /help.",
                          message.get("message_thread_id"))
            except TelegramError:
                pass

    # ---------- маршрутизация ----------

    def dispatch(self, update: dict) -> None:
        if "message" in update:
            self.on_message(update["message"])
        elif "channel_post" in update:
            self.on_channel_post(update["channel_post"])
        elif "callback_query" in update:
            self.on_callback(update["callback_query"])

    def send(self, chat_id: int, text: str, thread_id=None, **kwargs) -> dict | None:
        try:
            return self.tg.send_message(chat_id, text, thread_id=thread_id, **kwargs)
        except TelegramError as exc:
            print(f"[bot] send {chat_id}/{thread_id}: {exc}")
            return None


    def _relay_external(self, message: dict, owner_id: int) -> None:
        """Пересылает сообщение внешнего человека владельцу и не отвечает от себя."""
        chat = message.get("chat") or {}
        frm = message.get("from") or {}
        who = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or "без имени"
        username = f"@{frm['username']}" if frm.get("username") else "—"
        text = (message.get("text") or message.get("caption") or "").strip()
        kind = "файл" if self._has_file(message) else "текст"
        header = (f"📩 Сообщение боту {self.username}\n"
                  f"От: {who} ({username}, id {frm.get('id')})\n"
                  f"Тип: {kind}\n\n{text[:3000]}")
        self.send(owner_id, header)
        try:
            self.tg.call("forwardMessage", {"chat_id": owner_id,
                                            "from_chat_id": chat.get("id"),
                                            "message_id": message.get("message_id")})
        except Exception as exc:
            print(f"[relay] forward: {exc}")

    def on_message(self, message: dict) -> None:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            return
        thread_id = message.get("message_thread_id")
        self.store.touch_chat(chat_id, chat.get("title"), chat.get("type"))
        # Внешние (не из админки) пишут боту в личку — сразу пересылаем владельцу
        owner_id = int(os.environ.get("OWNER_CHAT_ID", "<OWNER_CHAT_ID>"))
        admins = set(self.config.admin_ids or [])
        if chat.get("type") == "private" and chat_id != owner_id and chat_id not in admins:
            self._relay_external(message, owner_id)
            return
        if self.store.monitor_has(chat_id):
            self._monitor_message(message)

        text = (message.get("text") or message.get("caption") or "").strip()
        print(f"[msg] chat={chat_id} thread={thread_id} file={self._has_file(message)} text={text[:80]!r}")
        if text and not text.startswith("/"):
            frm = message.get("from") or {}
            who = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or "—"
            self.store.add_chat_context(chat_id, thread_id, who, text)
        if text.lower().startswith(("/mail_here", "/почта_здесь")):
            self.cmd_mail_here(message, thread_id)
            return
        if text.lower().startswith(("/sales_here", "/реализация_здесь")):
            self.cmd_sales_here(message, thread_id)
            return
        if text.lower().startswith(("/payroll_here", "/зарплата_здесь")):
            self.cmd_payroll_here(message, thread_id)
            return
        if text.lower().startswith(("/buh_here", "/отчетность_здесь")):
            self.cmd_checklist_here(message, thread_id)
            return
        if text.lower().startswith(("/monitor_here", "/заявки_здесь")):
            self.cmd_monitor_here(message, thread_id)
            return
        # Раздел ЗРС доступен в любой теме: реестр заявок — не привязка к счетам.
        if text.startswith("/"):
            head = text.split(maxsplit=1)[0][1:].split("@")[0].lower()
            if ALIASES.get(head) in ZRS_COMMANDS:
                self.store.clear_zrs_pending(chat_id, thread_id)
                self.on_command(message, text)
                return
            if self.store.zrs_pending(chat_id, thread_id):
                self.store.clear_zrs_pending(chat_id, thread_id)
        elif not self._has_file(message) and self.store.zrs_pending(chat_id, thread_id):
            if self._zrs_pending_text(message, text, thread_id):
                return
        if not self._topic_allowed(chat, thread_id, text):
            low = text.lower()
            fname = ((message.get("document") or {}).get("file_name") or "").lower()
            if (chat.get("type") in ("group", "supergroup") and self._has_file(message)
                    and (any(w in low for w in ("счет", "счёт", "соглас", "оплат", "пп", "п/п",
                                               "платежное поручение", "платёжное поручение"))
                         or any(w in fname for w in ("пп", "п/п", "платеж", "платёж", "payment")))):
                print(f"[msg] счёт вне темы: thread={thread_id} text={text[:60]!r}")
                self.on_file(message)
                return
            return
        if text.startswith("/"):
            self.on_command(message, text)
            return
        if self._has_file(message):
            if (self._is_invoice_topic(chat_id, thread_id) and self._is_image(message)
                    and not self._explicit_invoice(text)):
                print(f"[bot] скриншот в теме счетов — не счёт, пропуск")
                return
            self.on_file(message)
            return
        if self._payment_pending_text(message, text, thread_id):
            return
        if self._pending_text(message, text, thread_id):
            return
        if self._invoice_context_text(message, text, thread_id):
            return
        if chat.get("type") == "private" and text:
            self.answer_question(chat_id, text, thread_id)
        elif chat.get("type") in ("group", "supergroup") and text:
            reply_to = message.get("reply_to_message") or {}
            mentioned = f"@{self.username}".lower() in text.lower()
            if (reply_to.get("from") or {}).get("username") == self.username or mentioned:
                self.answer_chat_question(chat_id, text, thread_id)

    def on_command(self, message: dict, text: str) -> None:
        chat = message.get("chat") or {}
        chat_id = chat["id"]
        thread_id = message.get("message_thread_id")
        head, _, args = text.partition(" ")
        raw = head[1:].split("@")[0].lower()
        command = ALIASES.get(raw)
        args = args.strip()

        if command is None:
            if chat.get("type") == "private":
                self.answer_question(chat_id, text)
            else:
                self.send(chat_id, "Не знаю такой команды. /help — список.", thread_id,
                          reply_to=message.get("message_id"))
            return
        if command == "id":
            self.cmd_id(chat, message)
            return
        if not self._allowed(chat_id, chat.get("type"), (message.get("from") or {}).get("id")):
            self.send(chat_id, "Я работаю только в своей рабочей группе. "
                               "Пришлите /id администратору для настройки.", thread_id)
            return

        handlers = {
            "start": self.cmd_start, "help": self.cmd_help,
            "task": self.cmd_task, "tasks": self.cmd_tasks, "mine": self.cmd_mine,
            "done": self.cmd_done, "del": self.cmd_del,
            "remind": self.cmd_remind, "reminders": self.cmd_reminders,
            "ask": self.cmd_ask, "find": self.cmd_find,
            "docs": self.cmd_docs, "summary": self.cmd_summary,
            "invoices": self.cmd_invoices, "ledger": self.cmd_ledger,
            "project": self.cmd_project, "article": self.cmd_article,
            "topic": self.cmd_topic, "payments": self.cmd_payments, "ai": self.cmd_ai,
            "web": self.cmd_web, "news": self.cmd_news,
            "mail": self.cmd_mail, "mail_topic": self.cmd_mail_topic,
            "sales": self.cmd_sales, "payroll": self.cmd_payroll,
            "checklist": self.cmd_checklist,
            "zrs": self.cmd_zrs, "zrs_add": self.cmd_zrs_add,
            "registers": self.cmd_registers,
        }
        handler = handlers.get(command)
        if handler:
            handler(message, args, thread_id)

    # ---------- доступ ----------

    def _allowed(self, chat_id: int, chat_type: str | None = None,
                 user_id: int | None = None) -> bool:
        if chat_type == "private":
            return not self.config.admin_ids or user_id in self.config.admin_ids
        return not self.config.allowed_chat_ids or chat_id in self.config.allowed_chat_ids

    def _topic_allowed(self, chat: dict, thread_id, text: str = "") -> bool:
        """Пока бот работает только в теме «Счета на согласование»."""
        if chat.get("type") == "private":
            return True
        # /topic — служебная команда регистрации темы, работает в любой теме
        if (text or "").strip().lower().startswith("/topic"):
            return True
        if not self.config.only_invoice_topic:
            return True
        if not thread_id:
            return False
        mail_topic = self.store.get_kv("mail_topic")
        if mail_topic and str(thread_id) == mail_topic:
            return True
        sales_topic = self.store.get_kv("sales_topic")
        if sales_topic and str(thread_id) == sales_topic:
            return True
        payroll_topic = self.store.get_kv("payroll_topic")
        if payroll_topic and str(thread_id) == payroll_topic:
            return True
        checklist_topic = self.store.get_kv("checklist_topic")
        if checklist_topic and str(thread_id) == checklist_topic:
            return True
        monitor_topic = self.store.get_kv("monitor_topic")
        if monitor_topic and str(thread_id) == monitor_topic:
            return True
        row = self.store.topic(chat["id"], thread_id)
        if row:
            kind = row["kind"] or self._kind_from_name(row["name"])
            return kind == "invoices"
        return bool(text) and looks_like_invoice(text)

    def _is_admin(self, user: dict) -> bool:
        return not self.config.admin_ids or user.get("id") in self.config.admin_ids

    def _bind(self, chat: dict) -> None:
        chat_id = chat["id"]
        if chat.get("type") in ("group", "supergroup") and not self.config.allowed_chat_ids:
            self.config.allowed_chat_ids.add(chat_id)
            self.store.set_kv("bound_chat", str(chat_id))
            print(f"[bot] привязан к чату {chat_id} «{chat.get('title')}»")

    # ---------- команды ----------

    def cmd_id(self, chat: dict, message: dict) -> None:
        user = message.get("from") or {}
        thread_id = message.get("message_thread_id")
        text = (f"<b>Чат</b>: <code>{chat['id']}</code>\n"
                f"Тип: {esc(chat.get('type'))}\n"
                f"Название: {esc(chat.get('title') or '—')}\n"
                f"Тема: <code>{thread_id or 'General'}</code>\n"
                f"Вы: {esc(self._user_label(user))} · <code>{user.get('id')}</code>")
        if self.username:
            text += f"\nБот: @{esc(self.username)}"
        self.send(chat["id"], text, thread_id, reply_to=message.get("message_id"))

    def cmd_start(self, message: dict, _args: str, thread_id) -> None:
        chat = message.get("chat") or {}
        self._bind(chat)
        self.send(chat["id"], WELCOME, thread_id, reply_to=message.get("message_id"))

    def cmd_help(self, message: dict, _args: str, thread_id) -> None:
        self.send(message["chat"]["id"], HELP, thread_id, reply_to=message.get("message_id"))

    def cmd_topic(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        if not args:
            self.send(chat_id, "Назовите тему: /topic Счета на согласование", thread_id)
            return
        if not thread_id:
            self.send(chat_id, "Эта команда работает внутри темы форума, не в General.", thread_id)
            return
        kind = self._kind_from_name(args)
        self.store.set_topic(chat_id, thread_id, args, kind)
        self.send(chat_id, f"✅ Тема записана: <b>{esc(args)}</b>"
                           + (f" ({kind})" if kind else ""), thread_id)

    def cmd_invoices(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        rows = self.store.invoices(chat_id, 10)
        if not rows:
            self.send(chat_id, "Счетов пока нет. Пришлите файл счёта — разберу.", thread_id)
            return
        lines = ["🧾 <b>Последние счета</b>"]
        for row in rows:
            lines.append(f"{STATUS_EMOJI.get(row['status'], '')} #{row['id']} · "
                         f"{esc(row['doc_no'] or 'б/н')} · {esc(row['supplier'] or '')} · "
                         f"{money(row['amount'])} · {esc(row['project'] or '—')}")
        self.send(chat_id, "\n".join(lines), thread_id)

    def cmd_ledger(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        rows = self.store.all_invoices()
        path = os.path.join(self.config.ledger_dir, "счета.csv")
        write_csv(path, rows)
        try:
            self.tg.send_document(chat_id, path, caption=f"Учёт счетов: {len(rows)} записей",
                                  thread_id=thread_id)
        except TelegramError as exc:
            self.send(chat_id, f"⚠️ Не смог отправить файл: {esc(str(exc))}", thread_id)

    def cmd_project(self, message: dict, args: str, thread_id) -> None:
        self._add_ref(message, args, thread_id, "project", USAGE["project"])

    def cmd_article(self, message: dict, args: str, thread_id) -> None:
        self._add_ref(message, args, thread_id, "article", USAGE["article"])

    def _add_ref(self, message: dict, args: str, thread_id, kind: str, usage: str) -> None:
        chat_id = message["chat"]["id"]
        if not args:
            self.send(chat_id, usage, thread_id)
            return
        if not self._is_admin(message.get("from") or {}):
            self.send(chat_id, "Добавлять справочник может администратор.", thread_id)
            return
        self.store.add_ref(kind, args)
        label = "Проект" if kind == "project" else "Статья"
        self.send(chat_id, f"✅ {label} добавлен: <b>{esc(args)}</b>", thread_id)

    def cmd_task(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        if not args:
            self.send(chat_id, USAGE["task"], thread_id)
            return
        now = self.now()
        cleaned, due = extract_deadline(args, now)
        assignee = None
        match = re.search(r"(?:^|\s)@([A-Za-z0-9_]{4,32})\b", cleaned)
        if match:
            assignee = match.group(1)
            cleaned = (cleaned[: match.start()] + " " + cleaned[match.end():]).strip()
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" ,.-")
        if not cleaned:
            self.send(chat_id, USAGE["task"], thread_id)
            return
        user = message.get("from") or {}
        task_id = self.store.add_task(chat_id, cleaned, assignee, due,
                                      self._user_label(user), user.get("id"))
        row = self.store.task(task_id)
        text = task_card(row, now)
        if assignee:
            text += f"\n\n@{esc(assignee)}, посмотри задачу."
        self.send(chat_id, text, thread_id, reply_markup=self._task_keyboard(task_id))

    def cmd_tasks(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        rows = self.store.open_tasks(chat_id, 30)
        self.send(chat_id, "📌 <b>Открытые задачи</b>\n\n" + task_list(rows, self.now()), thread_id)

    def cmd_mine(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        username = (message.get("from") or {}).get("username")
        if not username:
            self.send(chat_id, "У вас нет username в Telegram — задачи по @имени не находятся.", thread_id)
            return
        rows = self.store.tasks_for_person(chat_id, username)
        self.send(chat_id, f"🙋 <b>Мои задачи</b> (@{esc(username)})\n\n" + task_list(rows, self.now()), thread_id)

    def _task_and_permission(self, chat_id: int, args: str, user: dict):
        try:
            task_id = int(args.strip().lstrip("#"))
        except ValueError:
            return None, "Номер задачи должен быть числом, например /done 12."
        row = self.store.task(task_id)
        if not row or row["chat_id"] != chat_id:
            return None, "Задача не найдена."
        username = (user.get("username") or "").lower()
        allowed = (
            user.get("id") == row["creator_id"]
            or user.get("id") in self.config.admin_ids
            or (row["assignee"] and row["assignee"].lower() == username)
        )
        if not allowed:
            return None, "Закрыть или удалить задачу может автор, исполнитель или администратор."
        return row, None

    def cmd_done(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        if not args:
            self.send(chat_id, USAGE["done"], thread_id)
            return
        row, error = self._task_and_permission(chat_id, args, message.get("from") or {})
        if error:
            self.send(chat_id, error, thread_id)
            return
        self.store.complete_task(row["id"])
        self.send(chat_id, f"✅ Задача #{row['id']} закрыта.", thread_id)

    def cmd_del(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        if not args:
            self.send(chat_id, USAGE["del"], thread_id)
            return
        row, error = self._task_and_permission(chat_id, args, message.get("from") or {})
        if error:
            self.send(chat_id, error, thread_id)
            return
        self.store.delete_task(row["id"])
        self.send(chat_id, f"🗑 Задача #{row['id']} удалена.", thread_id)

    def cmd_remind(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        now = self.now()
        when, text = self._split_when(args, now, default_hour=10)
        if when is None or not text:
            self.send(chat_id, USAGE["remind"], thread_id)
            return
        if when <= now:
            self.send(chat_id, "Это время уже прошло — укажите будущее.", thread_id)
            return
        reminder_id = self.store.add_reminder(chat_id, text, when,
                                              self._user_label(message.get("from") or {}))
        self.send(chat_id, f"⏰ Напомню {esc(human_when(when, now))}:\n{esc(text)}\n<i>#{reminder_id}</i>",
                  thread_id)

    @staticmethod
    def _split_when(args: str, now: datetime, default_hour: int):
        tokens = args.split()
        best = None
        for count in range(1, min(7, len(tokens)) + 1):
            candidate = " ".join(tokens[:count])
            when, rest = parse_when(candidate, now, default_hour=default_hour)
            if when is not None and not rest and count < len(tokens):
                best = (when, " ".join(tokens[count:]).strip())
        return best if best else (None, args)

    def cmd_reminders(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        rows = self.store.reminders(chat_id)
        if not rows:
            self.send(chat_id, "Активных напоминаний нет.", thread_id)
            return
        now = self.now()
        text = "⏰ <b>Напоминания</b>\n\n" + "\n".join("• " + reminder_line(row, now) for row in rows)
        self.send(chat_id, text, thread_id)

    def cmd_ask(self, message: dict, args: str, thread_id) -> None:
        if not args:
            self.send(message["chat"]["id"], USAGE["ask"], thread_id)
            return
        self.answer_question(message["chat"]["id"], args, thread_id)

    def answer_question(self, chat_id: int, question: str, thread_id=None) -> None:
        fragments = self.kb.search(question, limit=3)
        fresh = bool(re.search(r"\b20(2[6-9]|[3-9]\d)\b|изменен|новый|новые|свеж|вступа|поправк",
                               question, re.I))
        if self.config.web_search and (fresh or not fragments):
            result = web_ask(question, self.config.llm_key, self.config.llm_base_url,
                             self.config.web_model)
            if result and result.get("answer"):
                prefix = ("🌐 <b>Свежие данные из интернета</b>" if fragments
                          else "📚 <i>В файлах проекта ответа нет — искал в интернете.</i>")
                self.send(chat_id, prefix + "\n\n"
                                   + md_light(cut(result["answer"], 2500))
                                   + self._sources_text(result.get("sources") or []), thread_id)
                return
        if not fragments:
            self.send(chat_id, "📚 Ни в базе знаний, ни в интернете ничего не нашёл. "
                               "Уточните запрос или /find по имени файла.", thread_id)
            return
        answer = None
        if self.config.ai_enabled:
            answer = llm_answer(question, fragments, self.config.llm_key,
                                model=self.config.llm_model,
                                base_url=self.config.llm_base_url)
        if answer:
            payment_trigger = any(x in answer.lower() for x in PAYMENT_TRIGGERS)
            payment_card = parse_payment_card(answer)
            if payment_card and self._send_payment_approval(chat_id, thread_id, payment_card, "AI"):
                return
            if payment_trigger:
                self.send(chat_id, "⚠️ Не смог разобрать карточку платежа. Ничего не подписываю и не отправляю. "
                                   "Пришлите сумму, получателя, проект и статьи отдельными строками.", thread_id)
                return
            sources = ", ".join(sorted({chunk.source for _, chunk in fragments}))
            footer = ("\n\n<i>Демо-ИИ: ответ сгенерирован бесплатным внешним сервисом. "
                      "Для конфиденциальных данных подключите ключ DeepSeek.</i>") if self.config.ai_demo else ""
            self.send(chat_id, f"🤖 {md_light(cut(answer, 3000))}\n\n<i>Источники: {esc(sources)}</i>{footer}", thread_id)
            return
        lines = ["📚 <b>Нашёл в базе знаний</b>"]
        for index, (score, chunk) in enumerate(fragments, 1):
            header = f" · {chunk.header}" if chunk.header else ""
            body = re.sub(r"\s+", " ", chunk.text).strip()
            lines.append(f"\n<b>{index}. {esc(chunk.source)}{esc(header)}</b>\n"
                         f"<blockquote>{esc(cut(body, 700))}</blockquote>")
        lines.append("\n<i>Это поиск по файлам проекта, не пересказ. Уточните запрос, если не то.</i>")
        self.send(chat_id, "\n".join(lines), thread_id)

    def cmd_find(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        if not args:
            self.send(chat_id, USAGE["find"], thread_id)
            return
        matches = self._find_files(args)
        if not matches:
            self.send(chat_id, "Ничего не нашёл: ни по имени, ни по содержимому.", thread_id)
            return
        lines = [f"🗂 <b>Найдено: {len(matches)}</b>"]
        for item in matches[:15]:
            mark = " · по тексту" if item["content"] and not item["path_hit"] else ""
            lines.append(f"• <code>{esc(item['rel'])}</code>{mark}")
        if len(matches) > 15:
            lines.append(f"<i>…и ещё {len(matches) - 15}</i>")
        self.send(chat_id, "\n".join(lines), thread_id)
        sent = 0
        for item in matches:
            if sent >= 5:
                break
            if not item["send"]:
                continue
            try:
                self.tg.send_document(chat_id, item["path"], caption=item["rel"], thread_id=thread_id)
                sent += 1
            except TelegramError as exc:
                print(f"[bot] не отправил {item['rel']}: {exc}")

    def cmd_docs(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        rows = self.store.recent_documents(chat_id, 10)
        if not rows:
            self.send(chat_id, "Входящих документов пока нет. Пришлите файл — сохраню.", thread_id)
            return
        lines = ["📁 <b>Последние входящие</b>"]
        for row in rows:
            when = parse_iso(row["created_at"]).strftime("%d.%m %H:%M")
            lines.append(f"• {when} · {esc(row['file_name'] or 'файл')} · {esc(row['sender'] or '')}\n"
                         f"  <code>{esc(row['saved_path'] or '')}</code>")
        self.send(chat_id, "\n".join(lines), thread_id)

    def cmd_summary(self, message: dict, _args: str, thread_id) -> None:
        self.send(message["chat"]["id"], self.build_digest(message["chat"]["id"], weekly=False), thread_id)

    # ---------- файлы ----------

    @staticmethod
    def _has_file(message: dict) -> bool:
        return any(message.get(key) for key in
                   ("document", "photo", "audio", "voice", "video", "video_note"))

    @staticmethod
    def _user_label(user: dict) -> str:
        if user.get("username"):
            return "@" + user["username"]
        name = " ".join(part for part in (user.get("first_name"), user.get("last_name")) if part)
        return name or str(user.get("id", ""))

    def _file_info(self, message: dict):
        document = message.get("document") or {}
        if document:
            return {"id": document["file_id"],
                    "name": document.get("file_name") or f"file_{message['message_id']}",
                    "size": document.get("file_size") or 0, "doc": True}
        if message.get("photo"):
            photo = message["photo"][-1]
            return {"id": photo["file_id"], "name": f"photo_{message['message_id']}.jpg",
                    "size": photo.get("file_size") or 0, "doc": True}
        if message.get("voice"):
            voice = message["voice"]
            return {"id": voice["file_id"], "name": f"voice_{message['message_id']}.ogg",
                    "size": voice.get("file_size") or 0, "doc": False}
        if message.get("audio"):
            audio = message["audio"]
            return {"id": audio["file_id"],
                    "name": audio.get("file_name") or f"audio_{message['message_id']}.mp3",
                    "size": audio.get("file_size") or 0, "doc": False}
        if message.get("video"):
            video = message["video"]
            return {"id": video["file_id"],
                    "name": video.get("file_name") or f"video_{message['message_id']}.mp4",
                    "size": video.get("file_size") or 0, "doc": False}
        return None

    def on_file(self, message: dict) -> None:
        chat_id = message["chat"]["id"]
        thread_id = message.get("message_thread_id")
        chat = message.get("chat") or {}
        if not self._allowed(chat_id, chat.get("type"), (message.get("from") or {}).get("id")):
            return
        info = self._file_info(message)
        if not info:
            return
        if info["size"] > Telegram.MAX_DOWNLOAD:
            self.send(chat_id, f"Файл {info['size'] / 1048576:.1f} МБ — больше лимита 20 МБ.", thread_id)
            return
        threading.Thread(target=self._process_file, args=(message, info), daemon=True).start()

    def _process_file(self, message: dict, info: dict) -> None:
        chat_id = message["chat"]["id"]
        thread_id = message.get("message_thread_id")
        done = threading.Event()

        def watchdog() -> None:
            if not done.wait(120):
                try:
                    self.send(chat_id, "⚠️ Разбор файла занял больше 2 минут. "
                                       "Пришлите PDF или скан крупнее — попробую снова.",
                              thread_id)
                except Exception:
                    pass

        threading.Thread(target=watchdog, daemon=True).start()
        try:
            self._process_file_inner(message, info)
        except Exception as exc:  # noqa: BLE001
            print(f"[bot] файл: {exc}")
            try:
                self.send(chat_id, f"⚠️ Не смог обработать файл: {esc(str(exc))}", thread_id)
            except Exception:
                pass
        finally:
            done.set()

    def _process_file_inner(self, message: dict, info: dict) -> None:
        chat_id = message["chat"]["id"]
        thread_id = message.get("message_thread_id")
        user = message.get("from") or {}
        sender = self._user_label(user)
        day = self.now().strftime("%Y-%m-%d")
        safe_name = SAFE.sub("_", info["name"]).strip("_") or "file"
        safe_user = SAFE.sub("", sender.lstrip("@"))[:24] or "user"
        folder = os.path.join(self.config.inbox_dir, day)
        dest = os.path.join(folder, f"{self.now().strftime('%H%M%S')}_{safe_user}_{safe_name}")
        try:
            self.tg.download(info["id"], dest)
        except TelegramError as exc:
            self.send(chat_id, f"⚠️ Не смог скачать файл: {esc(str(exc))}", thread_id)
            return

        text = ""
        if info["doc"] and info["name"].lower().endswith(
                (".pdf", ".docx", ".xlsx", ".jpg", ".jpeg", ".png", ".txt", ".csv")):
            try:
                text = extract_text(dest)
            except Exception as exc:  # noqa: BLE001
                print(f"[bot] extract: {exc}")
                if not (self._is_invoice_topic(chat_id, thread_id) and self._is_image(message)):
                    self.send(chat_id, f"⚠️ Не смог прочитать файл: {esc(str(exc))}", thread_id)
                text = ""
        low_name = (info.get("name") or "").lower()
        low_caption = (message.get("caption") or "").lower()
        pp_hint = any(k in low_name or k in low_caption for k in
                      ("пп", "п/п", "платежное поручение", "платёжное поручение", "оплачено"))
        kind = "payment_order" if (info["doc"] and pp_hint) else (self._classify(text, thread_id, chat_id) if info["doc"] else "file")

        if kind == "invoice" and self._is_own_invoice(text, info.get("name") or "", message.get("caption") or ""):
            print(f"[bot] свой исходящий счёт — пропуск: {info.get('name')}")
            return

        self.send(chat_id, "📥 Принял файл, разбираю…", thread_id, reply_to=message.get("message_id"))

        rel = os.path.relpath(dest, self.config.root_dir)
        doc_id = self.store.add_document(chat_id, message.get("message_id"), info["id"], info["name"],
                                         rel, message.get("caption"), sender, user.get("id"),
                                         kind, text[:20000], thread_id)
        threading.Thread(target=self.kb.build, daemon=True).start()

        if kind == "payment_order":
            self._handle_payment_order(message, text, thread_id, dest)
        elif kind == "invoice":
            if len(text.strip()) < 30:
                if not self._is_invoice_topic(chat_id, thread_id):
                    self.send(chat_id, "Не смог прочитать счёт с этого фото. Пришлите PDF, DOCX "
                                       "или скан крупнее — разберу.", thread_id)
            else:
                self._handle_invoice(message, text, thread_id, doc_id)
        elif kind == "contract":
            if len(text.strip()) < 30:
                self.send(chat_id, "Не смог прочитать договор. Пришлите PDF или DOCX.", thread_id)
            else:
                self._handle_contract(message, text, thread_id, doc_id, info["name"])
        elif info["name"].lower().endswith((".pdf", ".docx", ".doc")):
            self._ask_kind(chat_id, thread_id, doc_id, info["name"], "Файл сохранён. Что это?")
        else:
            hint = ""
            if info["name"].lower().endswith((".jpg", ".jpeg", ".png")):
                hint = "\nЕсли это счёт — пришлите его в тему «Счета на согласование»."
            self.send(chat_id, f"📎 Сохранил <b>{esc(info['name'])}</b> (№{doc_id})\n"
                               f"<code>{esc(rel)}</code>\nот {esc(sender)}{hint}", thread_id)

    def _is_invoice_topic(self, chat_id: int, thread_id) -> bool:
        if not thread_id:
            return False
        row = self.store.topic(chat_id, thread_id)
        if not row:
            return False
        return (row["kind"] or self._kind_from_name(row["name"])) == "invoices"

    def _is_image(self, message: dict) -> bool:
        if message.get("photo"):
            return True
        doc = message.get("document") or {}
        return (doc.get("mime_type") or "").startswith("image/")

    def _explicit_invoice(self, text: str) -> bool:
        low = (text or "").lower().replace("ё", "е")
        return any(w in low for w in ("счет", "счёт", "упд", "соглас", "оплат", "новый счет", "новый счёт"))

    def answer_chat_question(self, chat_id: int, question: str, thread_id) -> None:
        rows = self.store.recent_chat_context(chat_id, thread_id, 12)
        if not rows:
            self.answer_question(chat_id, question, thread_id)
            return
        context = "\n".join(f"{r['author']}: {r['text']}" for r in rows)
        if self.config.ai_enabled:
            ans = llm_answer(question, [(1.0, Chunk("чат «РЕЗУЛЬТАТ ООО»", "последние сообщения", context))],
                             self.config.llm_key, model=self.config.llm_model,
                             base_url=self.config.llm_base_url)
            if ans:
                self.send(chat_id, "🤖 " + md_light(cut(ans, 2500)), thread_id)
                return
        # без ИИ — не выдумываем и не просим счёт, просто фиксируем контекст
        self.send(chat_id, "Понял контекст обсуждения. Скажите, что именно проверить по документам ПТС-Р.", thread_id)

    def _is_own_invoice(self, text: str, name: str = "", caption: str = "") -> bool:
        data = parse_invoice(text or "")
        supplier = (data.get("supplier") or "").lower()
        inn = (data.get("inn") or "").replace(" ", "")
        if inn == "9734027066":
            return True
        if "результат" in supplier:
            return True
        low = (text or "").lower()
        for line in low.splitlines():
            if ("результат" in line and any(w in line for w in
                    ("поставщик", "продавец", "исполнитель", "ип/кпп продавца"))):
                return True
        return False

    def _handle_payment_order(self, message: dict, text: str, thread_id, path: str) -> None:
        chat_id = message["chat"]["id"]
        invoice = self._match_invoice_for_pp(chat_id, message, text)
        if not invoice:
            self.send(chat_id,
                      "📎 ПП сохранил, но не смог однозначно определить счёт. "
                      "Ответьте на карточку счёта этим файлом или пришлите ПП с суммой в подписи.",
                      thread_id)
            return
        self.store.mark_invoice_paid(invoice["id"], path)
        paid_invoice = self.store.invoice(invoice["id"])
        if paid_invoice:
            platform_sync.push(paid_invoice)
        payment = self.store.payment_by_invoice(invoice["id"])
        number = payment["number"] if payment else "—"
        supplier = invoice["supplier"] or "—"
        doc = f"№ {invoice['doc_no'] or 'б/н'} от {invoice['doc_date'] or '—'}"
        lines = [
            "✅ <b>Счёт оплачен</b>",
            f"Счёт: {esc(doc)}",
            f"Поставщик: {esc(supplier)}",
            f"Сумма: <b>{money(invoice['amount'])}</b>",
            f"Заявка: {esc(number)} · Проект: {esc(invoice['project'] or '—')}",
            f"ПП: <b>{esc(os.path.basename(path))}</b>",
            "",
            "@AfanasevaElena4 — платёжное поручение во вложении, можно отправлять заказчику.",
        ]
        self.send(invoice["chat_id"], "\n".join(lines), invoice["thread_id"])
        try:
            self.tg.send_document(invoice["chat_id"], path,
                                  caption=f"ПП к счёту {doc} · {money(invoice['amount'])}",
                                  thread_id=invoice["thread_id"])
        except Exception as exc:  # noqa: BLE001
            print(f"[bot] send PP: {exc}")
            self.send(invoice["chat_id"], f"⚠️ Не смог приложить ПП: {esc(str(exc))}",
                      invoice["thread_id"])

    def _match_invoice_for_pp(self, chat_id: int, message: dict, text: str):
        reply = message.get("reply_to_message") or {}
        if reply.get("message_id"):
            found = self.store.invoice_by_message(chat_id, reply["message_id"])
            if found:
                return found
        numbers = re.findall(r"\d[\d\s]{2,}[.,]\d{2}", text or "")
        amounts = []
        for raw in numbers:
            try:
                amounts.append(float(raw.replace(" ", "").replace(",", ".")))
            except ValueError:
                pass
        matches = []
        for invoice in self.store.open_invoices(chat_id):
            amount = float(invoice["amount"] or 0)
            if any(abs(value - amount) <= max(1.0, amount * 0.005) for value in amounts):
                matches.append(invoice)
        return matches[0] if len(matches) == 1 else None

    def _classify(self, text: str, thread_id, chat_id: int) -> str:
        low = text.lower()
        if "предмет договора" in low or low.count("договор") >= 3:
            return "contract"
        if looks_like_invoice(text):
            return "invoice"
        if looks_like_contract(text):
            return "contract"
        topic = self._topic_kind(chat_id, thread_id)
        if topic in ("invoices", "contracts"):
            return "invoice" if topic == "invoices" else "contract"
        return "unknown"

    def _ask_kind(self, chat_id: int, thread_id, doc_id: int, file_name: str, prompt: str) -> None:
        keyboard = {"inline_keyboard": [[
            {"text": "🧾 Это счёт", "callback_data": f"kd:{doc_id}:inv"},
            {"text": "📄 Договор", "callback_data": f"kd:{doc_id}:con"},
            {"text": "📁 Другой", "callback_data": f"kd:{doc_id}:oth"},
        ]]}
        self.send(chat_id, f"{prompt}\n<code>{esc(file_name)}</code>", thread_id,
                  reply_markup=keyboard)

    # ---------- темы ----------

    @staticmethod
    def _kind_from_name(name: str | None) -> str | None:
        if not name:
            return None
        low = name.lower()
        for kind, words in TOPIC_WORDS:
            if any(word in low for word in words):
                return kind
        return None

    def _topic_kind(self, chat_id: int, thread_id) -> str | None:
        if not thread_id:
            return "general"
        row = self.store.topic(chat_id, thread_id)
        if row:
            return row["kind"] or self._kind_from_name(row["name"])
        return None

    # ---------- счёт ----------

    def _handle_invoice(self, message: dict, text: str, thread_id, doc_id: int) -> None:
        chat_id = message["chat"]["id"]
        caption = (message.get("caption") or "").strip()
        data = parse_invoice(text, caption)
        score = sum(1 for value in (data.get("inn"), data.get("doc_no"), data.get("amount")) if value)
        if score <= 1 and len(text) < 600:
            self.send(chat_id, "Не смог надёжно разобрать счёт: нет номера, ИНН или суммы. "
                               "Пришлите PDF, DOCX или фото крупнее — разберу.", thread_id)
            return
        plate = data.get("plate")
        if plate and not data.get("project"):
            match = next((ref for ref in self.store.refs("project", 50)
                          if plate.replace(" ", "").lower() in ref.replace(" ", "").lower()), None)
            if match:
                data["project"] = match
            else:
                data["flags"].append(f"машина {plate}: добавьте проект /project")

        # Автоподстановка юрлица и банковских реквизитов по ИНН/БИК из ранее сохранённых счетов
        supplier = (data.get("supplier") or "").strip()
        known = self.store.supplier_lookup(data.get("inn"), data.get("bik"))
        if known:
            if not supplier or supplier.lower() in {"уточнить", "неизвестно"}:
                data["supplier"] = known["supplier"]
                data["flags"].append("поставщик подставлен по ИНН/БИК из истории")
            for field in ("inn", "kpp", "bank_name", "bank_account", "bik", "corr_account"):
                if not (data.get(field) or "").strip() and known[field]:
                    data[field] = known[field]
        duplicate = self.store.find_duplicate(chat_id, data.get("inn"), data.get("doc_no"),
                                              data.get("amount"))
        if duplicate:
            data["flags"].append(f"похожий счёт уже есть: #{duplicate['id']}")
        user = message.get("from") or {}
        invoice_id = self.store.create_invoice(chat_id, thread_id, message.get("message_id"), data,
                                               self._user_label(user), user.get("id"))
        if thread_id and not self.store.topic(chat_id, thread_id):
            self.store.set_topic(chat_id, thread_id, TOPIC_NAMES["invoices"], "invoices")
        invoice = self.store.invoice(invoice_id)
        self._sync_invoice(invoice)
        if doc_id:
            doc = self.store.document(doc_id)
            if doc and doc["saved_path"]:
                platform_sync.upload_invoice(invoice, doc["saved_path"])
        sent = self.send(chat_id, self._invoice_card(invoice), thread_id,
                         reply_markup=self._invoice_keyboard(invoice_id),
                         reply_to=message.get("message_id"))
        if sent:
            self.store.update_invoice(invoice_id, message_id=sent["message_id"])

    @staticmethod
    def _invoice_purpose(invoice) -> str:
        value = (invoice["subject"] or "").strip()
        # В старых карточках в «Предмет» попадал текст из договора — не показываем мусор.
        return "" if is_junk_line(value) else value

    @staticmethod
    def _invoice_project(invoice) -> str:
        value = (invoice["project"] or "").strip()
        return "" if value == "уточнить" else value

    @staticmethod
    def _invoice_article(invoice) -> str:
        value = (invoice["article"] or "").strip()
        return "" if value == "уточнить" else value

    @staticmethod
    def _supplier_line(invoice) -> str:
        supplier = (invoice["supplier"] or "").strip()
        inn = (invoice["inn"] or "").strip()
        if supplier.upper().startswith("ИНН "):
            return f"Поставщик: <b>{esc(supplier)}</b>"
        if supplier:
            tail = f" · ИНН {esc(inn)}" if inn else ""
            return f"Поставщик: <b>{esc(supplier)}</b>{tail}"
        if inn:
            return f"Поставщик: <b>ИНН {esc(inn)}</b>"
        return "Поставщик: <b>не распознан</b>"

    def _invoice_card(self, invoice) -> str:
        number = invoice["doc_no"] or "б/н"
        document_date = f" от {invoice['doc_date']}" if invoice["doc_date"] else ""
        lines = [f"🧾 <b>Счёт № {esc(number)}{esc(document_date)}</b>",
                 self._supplier_line(invoice)]
        vat = invoice["vat_amount"]
        rate = invoice["vat_rate"]
        vat_line = f"Сумма: <b>{money(invoice['amount'])}</b>"
        if vat is not None:
            vat_line += f" · НДС {int(rate) if rate else 0}%: {money(vat)}"
        elif rate == 0:
            vat_line += " · без НДС"
        lines.append(vat_line)
        purpose = self._invoice_purpose(invoice)
        lines.append(f"Назначение: <b>{esc(purpose) if purpose else '— не распознано'}</b>")
        project = self._invoice_project(invoice)
        article = self._invoice_article(invoice)
        project_text = esc(project) if project else "— выберите"
        article_text = esc(article) if article else "— выберите"
        lines.append(f"Проект: <b>{project_text}</b> · Статья: <b>{article_text}</b>")
        if invoice["status"] == "pending" and (not project or not article):
            lines.append("<i>Выберите проект и статью кнопками ниже — без них счёт "
                         "не согласовать.</i>")
        lines.append("Плательщик: " + ("ООО «Результат» ✓" if invoice["payer_ok"] else "⚠️ не ООО «Результат»"))
        status_line = f"Статус: {STATUS_EMOJI.get(invoice['status'], '')} {esc(self._status_text(invoice))}"
        lines.append(status_line)
        flags = [flag for flag in (invoice["flags"] or "").split(",") if flag]
        for flag in flags:
            lines.append(f"⚠️ {esc(flag)}")
        return "\n".join(lines)

    @staticmethod
    def _status_text(invoice) -> str:
        if invoice["status"] == "approved":
            return f"согласован · {invoice['decided_by'] or ''} · {invoice['decided_at'] or ''}"
        if invoice["status"] == "rejected":
            return f"отклонён · {invoice['reject_reason'] or 'без причины'}"
        return "на согласовании"

    PICK_LIMIT = 8

    def _ref_values(self, field: str) -> list[str]:
        """Значения для кнопок: канонические машины/статьи, затем справочник."""
        preferred = PROJECT_NAMES if field == "project" else ARTICLE_PREFERRED
        ordered = list(preferred)
        ordered += [value for value in self.store.refs(field, 50) if value not in ordered]
        return ordered[:self.PICK_LIMIT]

    @staticmethod
    def _choice_rows(values: list[str], prefix: str, invoice_id: int) -> list[list[dict]]:
        rows, chunk = [], []
        for index, value in enumerate(values):
            chunk.append({"text": value, "callback_data": f"{prefix}:{invoice_id}:{index}"})
            if len(chunk) == 2:
                rows.append(chunk)
                chunk = []
        if chunk:
            rows.append(chunk)
        return rows

    def _invoice_keyboard(self, invoice_id: int) -> dict:
        invoice = self.store.invoice(invoice_id)
        rows = []
        if invoice and invoice["status"] == "pending":
            if not self._invoice_project(invoice):
                rows += self._choice_rows(self._ref_values("project"), "ipv", invoice_id)
            if not self._invoice_article(invoice):
                rows += self._choice_rows(self._ref_values("article"), "isv", invoice_id)
        rows.append([{"text": "🟢 Согласовать", "callback_data": f"ia:{invoice_id}"},
                     {"text": "🔴 Отклонить", "callback_data": f"ir:{invoice_id}"}])
        rows.append([{"text": "✏️ Проект", "callback_data": f"ip:{invoice_id}"},
                     {"text": "📂 Статья", "callback_data": f"is:{invoice_id}"}])
        return {"inline_keyboard": rows}

    def _sync_invoice(self, invoice) -> None:
        try:
            write_csv(os.path.join(self.config.ledger_dir, "счета.csv"), self.store.all_invoices())
        except OSError as exc:
            print(f"[ledger] csv: {exc}")
        if self.config.sheets_url:
            row = row_for(invoice)
            payment = self.store.payment_by_invoice(invoice["id"])
            if payment:
                row[10] = f"{row[10]} · {payment['number']}"
            push_row(self.config.sheets_url, self.config.sheets_token, row)
        platform_sync.push(invoice)

    def _refresh_invoice(self, invoice_id: int, reply_markup=None) -> None:
        invoice = self.store.invoice(invoice_id)
        if not invoice or not invoice["message_id"]:
            return
        try:
            self.tg.edit_message_text(invoice["chat_id"], invoice["message_id"],
                                      self._invoice_card(invoice), reply_markup=reply_markup)
        except TelegramError as exc:
            print(f"[bot] edit invoice: {exc}")

    def _invoice_context_text(self, message: dict, text: str, thread_id) -> bool:
        """Проект/статья отдельным сообщением в теме счетов (подпись не всегда доходит)."""
        chat = message.get("chat") or {}
        if chat.get("type") not in ("group", "supergroup") or not thread_id or not text:
            return False
        if len(text) > 400:
            return False
        invoice = self.store.latest_pending_invoice(chat["id"], thread_id)
        if not invoice:
            return False
        low = text.lower().replace("ё", "е")
        has_marker = bool(re.search(r"проект|стать[яию]", low))
        if not has_marker and not re.search(r"(?<!\d)(0887|0611|0610|3758|8236)(?!\d)", low):
            return False
        project = parse_project(text, allow_bare=True)
        article = parse_article_field(text)
        if not article and (project or re.search(r"стать[яию]", low)):
            article = guess_article(text)
        fields, changed = {}, []
        if project and project != self._invoice_project(invoice):
            fields["project"] = project
            changed.append(f"проект: {project}")
        if article and article != self._invoice_article(invoice):
            fields["article"] = article
            changed.append(f"статья: {article}")
        if not fields:
            return False
        self.store.update_invoice(invoice["id"], **fields)
        for field, value in fields.items():
            self.store.add_ref(field, value)
        invoice = self.store.invoice(invoice["id"])
        self._sync_invoice(invoice)
        self._refresh_invoice(invoice["id"], self._invoice_keyboard(invoice["id"]))
        note = f"✅ Счёт #{invoice['id']}: " + ", ".join(changed)
        if self._invoice_project(invoice) and self._invoice_article(invoice):
            note += "\nПроверьте карточку и нажмите 🟢 Согласовать."
        self.send(chat["id"], note, thread_id, reply_to=message.get("message_id"))
        return True

    def cmd_web(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        if not args:
            self.send(chat_id, "Что искать в интернете? Например: /web изменения НДС 2027", thread_id)
            return
        result = web_ask(args, self.config.llm_key, self.config.llm_base_url,
                         self.config.web_model)
        if not result or not result.get("answer"):
            self.send(chat_id, "Поиск не дал ответа. Проверьте запрос.", thread_id)
            return
        self.send(chat_id, "🌐 <b>Интернет</b>\n\n"
                           + md_light(cut(result["answer"], 2500))
                           + self._sources_text(result.get("sources") or []), thread_id)

    def cmd_news(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        folder = os.path.join(self.config.root_dir, "Работа", "новости")
        files = sorted(glob.glob(os.path.join(folder, "*.md")))
        if not files:
            self.send(chat_id, "Еженедельная выгрузка ещё не делалась. "
                               "Она запускается по расписанию KB_REFRESH.", thread_id)
            return
        with open(files[-1], encoding="utf-8") as fh:
            text = fh.read()
        self.send(chat_id, "<b>Свежие документы</b>\n\n" + esc(text[:3500]), thread_id)

    def refresh_knowledge(self) -> str:
        script = os.path.join(self.config.root_dir, "tools", "source_watch.py")
        if not os.path.exists(script):
            raise RuntimeError("нет tools/source_watch.py")
        result = subprocess.run([sys.executable, script, "--days", "7"],
                                capture_output=True, text=True, timeout=240)
        text = (result.stdout or "").strip()
        if not text:
            text = "За последние 7 дней нового по налоговой теме не нашлось."
        folder = os.path.join(self.config.root_dir, "Работа", "новости")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{self.now():%Y-%m-%d}.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"# Свежие документы ФНС и КонсультантПлюс на {self.now():%d.%m.%Y}\n\n{text}\n")
        self.kb.build()
        print(f"[kb] обновление: {path} ({len(text)} символов)")
        return path

    def _sources_text(self, sources: list[dict]) -> str:
        if not sources:
            return "\n\n<i>Источники не приложены — проверьте ответ вручную.</i>"
        lines = ["\n\n<b>Источники</b>"]
        for item in sources[:self.config.web_search_limit]:
            url = html.escape(item.get("url") or "", quote=True)
            title = esc(cut(item.get("title") or url, 110))
            lines.append(f'• <a href="{url}">{title}</a>')
        return "\n".join(lines)

    # ---------- почта ----------

    def on_channel_post(self, post: dict) -> None:
        chat = post.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None:
            return
        if self.store.monitor_has(chat_id):
            self._monitor_message(post)

    def cmd_monitor_here(self, message: dict, thread_id) -> None:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat.get("type") not in ("group", "supergroup") or not thread_id:
            self.send(chat_id, "Эту команду нужно отправить внутри темы «Заявки на технику».", thread_id)
            return
        self.store.set_kv("monitor_topic", str(thread_id))
        self.store.set_kv("monitor_chat", str(chat_id))
        self.send(chat_id, "🛠 Тема привязана. Сюда буду присылать заявки на автокран 32 т "
                           "и экскаваторы-погрузчики из подключённых каналов.", thread_id)

    def cmd_monitor_add(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        arg = (args or "").strip()
        if not arg:
            self.send(chat_id, "Использование: /monitor_add @канал или /monitor_add -1001234567890", thread_id)
            return
        try:
            target = self.tg.call("getChat", {"chat_id": arg})
        except TelegramError as exc:
            self.send(chat_id, f"Не вижу этот чат: {esc(str(exc))}\n"
                               "Добавьте бота в канал/чат (в канал — администратором) и повторите.",
                      thread_id)
            return
        target_id = target.get("id")
        title = target.get("title") or target.get("username") or str(target_id)
        me = self.tg.get_me()
        try:
            member = self.tg.call("getChatMember", {"chat_id": target_id, "user_id": me["id"]})
            status = member.get("status")
        except TelegramError:
            status = "unknown"
        ok = status in ("creator", "administrator", "member")
        if target.get("type") == "channel" and status not in ("creator", "administrator"):
            ok = False
        if not ok:
            self.send(chat_id, f"Бот есть в «{esc(title)}», но прав недостаточно (статус: {esc(status)}). "
                               "Для канала нужен администратор.", thread_id)
            return
        self.store.monitor_add(target_id, title, target.get("username"))
        self.send(chat_id, f"✅ Добавил в мониторинг: <b>{esc(title)}</b>\n"
                           f"ID: <code>{target_id}</code>", thread_id)

    def cmd_monitor_list(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        rows = self.store.monitor_list()
        if not rows:
            self.send(chat_id, "Каналы/чаты для мониторинга не добавлены. /monitor_add @канал", thread_id)
            return
        lines = ["🛠 <b>Мониторинг заявок</b>"]
        for row in rows:
            lines.append(f"• {esc(row['title'] or '—')} · <code>{row['chat_id']}</code>")
        self.send(chat_id, "\n".join(lines), thread_id)

    def cmd_monitor_del(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        arg = (args or "").strip()
        rows = self.store.monitor_list()
        target = next((r for r in rows if str(r["chat_id"]) == arg
                       or (r.get("username") and "@" + r["username"].lstrip("@") == arg)), None)
        if not target:
            self.send(chat_id, "Не нашёл такой канал в списке. /monitor_list", thread_id)
            return
        self.store.monitor_remove(target["chat_id"])
        self.send(chat_id, f"Убрал из мониторинга: {esc(target['title'] or target['chat_id'])}", thread_id)

    def cmd_monitor(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        rows = self.store.monitor_list()
        topic = self.store.get_kv("monitor_topic")
        self.send(chat_id,
                  f"🛠 Мониторинг заявок\n"
                  f"Каналов/чатов: {len(rows)}\n"
                  f"Тема: {'есть' if topic else 'не привязана — /monitor_here в теме «Заявки на технику»'}\n"
                  f"Ключи: автокран 32 т, экскаватор-погрузчик, JCB 3CX/4CX\n"
                  f"Добавить: /monitor_add @канал", thread_id)

    def _monitor_message(self, message: dict) -> None:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        text = (message.get("text") or message.get("caption") or "").strip()
        if not text or not MONITOR_RE.search(text):
            return
        message_id = message.get("message_id")
        if not self.store.monitor_mark(chat_id, message_id):
            return
        topic = self.store.get_kv("monitor_topic")
        target = self.store.get_kv("monitor_chat")
        if not topic or not target:
            print("[monitor] тема «Заявки на технику» не привязана")
            return
        username = (chat.get("username") or "").lstrip("@")
        if username:
            link = f"https://t.me/{username}/{message_id}"
        else:
            link = f"https://t.me/c/{str(chat_id).replace('-100', '')}/{message_id}"
        title = chat.get("title") or username or str(chat_id)
        lines = [
            "🛠 <b>Заявка на технику</b>",
            f"Канал/чат: <b>{esc(title)}</b>",
            f"Сообщение: {esc(cut(text, 900))}",
            f"Ссылка: {esc(link)}",
        ]
        self.send(int(target), "\n".join(lines), thread_id=int(topic))

    def cmd_checklist_here(self, message: dict, thread_id) -> None:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat.get("type") not in ("group", "supergroup") or not thread_id:
            self.send(chat_id, "Эту команду нужно отправить внутри темы «Отчетность и бухгалтерия».", thread_id)
            return
        self.store.set_kv("checklist_topic", str(thread_id))
        self.store.set_kv("checklist_chat", str(chat_id))
        self.store.set_kv("checklist_digest", self.now().date().isoformat())
        self.send(chat_id, "📋 Тема привязана. По понедельникам в 10:00 буду присылать "
                           "долги по чек-листу. Проверить: /checklist now.", thread_id)

    def cmd_checklist(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        items = checklist.read(self.config.root_dir)
        if (args or "").strip().lower() in ("now", "сейчас", "проверь"):
            self.send(chat_id, checklist.build_text(items, money, self.now()), thread_id)
            return
        topic = self.store.get_kv("checklist_topic")
        hour, minute = self.config.checklist_check or (0, 10, 0)
        self.send(chat_id,
                  f"📋 Чек-лист: пунктов {len(items)}\n"
                  f"Тема: {'есть' if topic else 'не привязана — /buh_here в теме «Отчетность и бухгалтерия»'}\n"
                  f"Расписание: понедельник {hour:02d}:{minute:02d}\n"
                  f"Проверить: /checklist now",
                  thread_id)

    def send_checklist_digest(self) -> None:
        topic = self.store.get_kv("checklist_topic")
        chat = self.store.get_kv("checklist_chat")
        if not topic or not chat:
            print("[checklist] тема «Отчетность и бухгалтерия» не привязана")
            return
        items = checklist.read(self.config.root_dir)
        self.send(int(chat), checklist.build_text(items, money, self.now()), thread_id=int(topic))

    def cmd_payroll_here(self, message: dict, thread_id) -> None:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat.get("type") not in ("group", "supergroup") or not thread_id:
            self.send(chat_id, "Эту команду нужно отправить внутри темы «Зарплата и кадры».", thread_id)
            return
        self.store.set_kv("payroll_topic", str(thread_id))
        self.store.set_kv("payroll_chat", str(chat_id))
        self.store.set_kv("payroll_check", self.now().date().isoformat())
        self.send(chat_id, "💸 Тема привязана. Напоминания о зарплате буду присылать с 09:00, "
                           "начиная с 5 дней до выплаты, каждый день до кнопки «Оплачено».",
                  thread_id)

    def cmd_payroll(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        items = payroll.read(self.config.root_dir, self.now())
        if not items:
            self.send(chat_id, "Не смог прочитать выплаты из дашборда.", thread_id)
            return
        if (args or "").strip().lower() in ("now", "сейчас", "проверь"):
            due = [item for item in items if item["days_left"] <= 5
                   and not self.store.payroll_is_paid(item["period"])]
            if not due:
                self.send(chat_id, "Сейчас нет выплат в пятидневном окне.", thread_id)
                return
            for item in due:
                self.send(chat_id, self._payroll_text(item), thread_id,
                          reply_markup=self._payroll_keyboard(item["period"]))
            return
        topic = self.store.get_kv("payroll_topic")
        lines = ["💸 <b>Зарплата и кадры</b>",
                 f"Тема: {'есть' if topic else 'не привязана — /payroll_here в теме «Зарплата и кадры»'}"]
        for item in items:
            status = "оплачено" if self.store.payroll_is_paid(item["period"]) else "не оплачено"
            lines.append(f"• {item['title']}: {item['date']:%d.%m.%Y} — {money(item['amount'])} "
                         f"({item['days_left']} дн., {status})")
        lines.append(f"Проверка: ежедневно в 09:00; сейчас: /payroll now")
        self.send(chat_id, "\n".join(lines), thread_id)

    def send_payroll_reminders(self) -> None:
        topic = self.store.get_kv("payroll_topic")
        chat = self.store.get_kv("payroll_chat")
        if not topic or not chat:
            print("[payroll] тема «Зарплата и кадры» не привязана")
            return
        today = self.now().date().isoformat()
        for item in payroll.read(self.config.root_dir, self.now()):
            if item["days_left"] > 5 or item["days_left"] < -45:
                continue
            if self.store.payroll_is_paid(item["period"]):
                continue
            sent_key = f"payroll_sent:{item['period']}"
            if self.store.get_kv(sent_key) == today:
                continue
            self.send(int(chat), self._payroll_text(item), thread_id=int(topic),
                      reply_markup=self._payroll_keyboard(item["period"]))
            self.store.set_kv(sent_key, today)

    def _payroll_text(self, item: dict) -> str:
        days = item["days_left"]
        if days > 0:
            when = f"через {days} дн."
        elif days == 0:
            when = "сегодня"
        else:
            when = f"просрочено на {-days} дн."
        return (f"💸 <b>{item['title']} · {item['date']:%d.%m.%Y}</b>\n"
                f"{when} · к выплате <b>{money(item['amount'])}</b>\n"
                f"<i>По данным дашборда. Отметьте оплату кнопкой — напоминания прекратятся.</i>")

    @staticmethod
    def _payroll_keyboard(period: str) -> dict:
        return {"inline_keyboard": [[
            {"text": "✅ Оплачено", "callback_data": f"pay:{period}"}
        ]]}

    def _callback_payroll(self, callback, chat_id, parts, user) -> None:
        period = ":".join(parts[1:])
        if not period.startswith(("advance:", "final:")):
            return
        self.store.mark_payroll_paid(period, self._user_label(user))
        self._answer(callback["id"], "Отмечено как оплачено")
        message = callback.get("message") or {}
        try:
            self.tg.edit_message_text(
                chat_id, message.get("message_id"),
                (message.get("text") or "") + f"\n\n✅ <b>Оплачено</b> · {esc(self._user_label(user))}",
                reply_markup={"inline_keyboard": []})
        except TelegramError as exc:
            print(f"[bot] payroll edit: {exc}")

    def cmd_sales_here(self, message: dict, thread_id) -> None:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat.get("type") not in ("group", "supergroup") or not thread_id:
            self.send(chat_id, "Эту команду нужно отправить внутри темы «Реализация» в группе.", thread_id)
            return
        self.store.set_kv("sales_topic", str(thread_id))
        self.store.set_kv("sales_chat", str(chat_id))
        self.store.set_kv("sales_digest", self.now().date().isoformat())
        self.send(chat_id, "📦 Тема привязана. По понедельникам в 10:00 буду присылать сводку "
                           "по УПД и оплатам. Проверить сейчас: /sales now в личке.", thread_id)

    def cmd_sales(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        arg = (args or "").strip().lower()
        info = sales.read(self.config.root_dir)
        if not info:
            self.send(chat_id, "Не смог прочитать Дашборд/data/finance.json.", thread_id)
            return
        if arg in ("now", "сейчас", "проверь"):
            self.send(chat_id, sales.build_text(info, money), thread_id)
            return
        topic = self.store.get_kv("sales_topic")
        hour, minute = self.config.sales_check or (0, 10, 0)
        self.send(chat_id,
                  f"📦 Реализация\n"
                  f"Тема: {'есть' if topic else 'не привязана — /sales_here в теме «Реализация»'}\n"
                  f"Расписание: понедельник {hour:02d}:{minute:02d}\n"
                  f"Проверить сейчас: /sales now",
                  thread_id)

    def send_sales_digest(self) -> None:
        topic = self.store.get_kv("sales_topic")
        chat = self.store.get_kv("sales_chat")
        if not topic or not chat:
            print("[sales] тема «Реализация» не привязана")
            return
        info = sales.read(self.config.root_dir)
        if not info:
            print("[sales] нет finance.json")
            return
        self.send(int(chat), sales.build_text(info, money), thread_id=int(topic))

    def cmd_mail(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        arg = (args or "").strip().lower()
        if not self.config.mail_enabled:
            self.send(chat_id,
                      "📬 Почта не подключена.\n\n"
                      "В <code>.env</code>:\n"
                      "<code>MAIL_USER="<MAIL_ACCOUNT>"</code>\n"
                      "<code>MAIL_PASSWORD=пароль-приложения</code>\n\n"
                      "Пароль создаётся в Mail.ru: Настройки → Безопасность → "
                      "Пароли для внешних приложений → IMAP. В чат его не отправляйте.",
                      thread_id)
            return
        if arg in ("now", "сейчас", "проверь", "check"):
            self.send(chat_id, "Проверяю почту…", thread_id)
            important = self._collect_mail(mark=False, days=7)
            if not important:
                self.send(chat_id, "Новых важных писем нет.", thread_id)
                return
            self.send(chat_id, self._mail_digest_text(important), thread_id)
            return
        hour, minute = self.config.mail_check_at or (9, 0)
        topic = self.store.get_kv("mail_topic")
        self.send(chat_id,
                  f"📬 Почта: <code>{esc(self.config.mail_user)}</code>\n"
                  f"Проверка: ежедневно в {hour:02d}:{minute:02d}\n"
                  f"Тема «Почта»: {'есть' if topic else 'не создана — /mail_topic'}\n"
                  f"Проверить сейчас: /mail now",
                  thread_id)

    def cmd_mail_here(self, message: dict, thread_id) -> None:
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat.get("type") not in ("group", "supergroup") or not thread_id:
            self.send(chat_id, "Эту команду нужно отправить внутри темы «Почта» в группе.", thread_id)
            return
        self.store.set_kv("mail_topic", str(thread_id))
        self.store.set_kv("mail_chat", str(chat_id))
        self.store.set_kv("mail_digest", self.now().date().isoformat())
        self.send(chat_id, "📬 Тема привязана к почте. Сюда буду присылать важные письма "
                           "каждый день в 09:00. Проверить сейчас: /mail now в личке.",
                  thread_id)

    def cmd_mail_topic(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        existing = self.store.get_kv("mail_topic")
        if existing:
            self.send(chat_id, f"Тема «Почта» уже есть (id {existing}).", thread_id)
            return
        group_id = next(iter(self.config.allowed_chat_ids), None)
        if not group_id:
            self.send(chat_id, "Не знаю ID группы — задайте ALLOWED_CHAT_IDS в .env.", thread_id)
            return
        try:
            result = self.tg.call("createForumTopic", {
                "chat_id": group_id, "name": self.config.mail_topic_name})
            topic_id = result["message_thread_id"]
            self.store.set_kv("mail_topic", str(topic_id))
            self.store.set_kv("mail_chat", str(group_id))
            self.store.set_kv("mail_digest", self.now().date().isoformat())
            self.send(group_id, "📬 Тема «Почта» создана. Сюда буду присылать важные письма "
                                "раз в день в 09:00.", thread_id=topic_id)
            self.send(chat_id, f"Готово: тема «Почта» создана (id {topic_id}).", thread_id)
        except TelegramError as exc:
            self.send(chat_id, f"Не смог создать тему: {esc(str(exc))}\n"
                               "Выдайте боту право «Управление темами» и повторите /mail_topic.",
                      thread_id)

    def send_mail_digest(self) -> None:
        if not self.config.mail_enabled:
            return
        topic = self.store.get_kv("mail_topic")
        chat = self.store.get_kv("mail_chat")
        if not topic or not chat:
            print("[mail] тема «Почта» не создана")
            return
        important = self._collect_mail()
        if not important:
            print("[mail] важных писем нет")
            return
        self.send(int(chat), self._mail_digest_text(important), thread_id=int(topic))

    def _collect_mail(self, mark: bool = True, days: int = 2) -> list[dict]:
        messages = mail_fetch(self.config.mail_user, self.config.mail_password,
                              self.config.mail_imap_host, self.config.mail_imap_port,
                              limit=40, days=days)
        messages = [item for item in messages if not self.store.mail_is_seen(item["uid"])]
        if mark:
            for item in messages:
                self.store.mark_mail_seen(item["uid"])
        return [item for item in messages if item["important"]]

    def _mail_digest_text(self, messages: list[dict]) -> str:
        total = len(messages)
        messages = messages[:10]
        summaries = self._mail_summaries(messages)
        lines = ["📬 <b>Важные письма</b>"]
        for index, item in enumerate(messages, 1):
            lines.append(f"\n{index}. <b>{esc(cut(item['subject'], 120))}</b>")
            lines.append(f"   От: {esc(cut(item['sender'], 90))} · {esc(item['when'])}")
            summary = summaries[index - 1] if index - 1 < len(summaries) else ""
            if summary:
                lines.append(f"   {esc(cut(summary, 320))}")
            if item["attachments"]:
                lines.append(f"   📎 {esc(', '.join(item['attachments'][:5]))}")
        if total > 10:
            lines.append(f"\n<i>…и ещё {total - 10} важных писем.</i>")
        return "\n".join(lines)

    def _mail_summaries(self, messages: list[dict]) -> list[str]:
        fallback = [cut(item["body"], 220) for item in messages]
        if not self.config.ai_enabled or not messages:
            return fallback
        payload = "\n\n".join(
            f"{i}. От: {item['sender']}\nТема: {item['subject']}\n{item['body'][:700]}"
            for i, item in enumerate(messages, 1)
        )
        prompt = ("Ты помощник логиста ООО «Результат». По каждому письму дай 1–2 строки: "
                  "кто пишет, суть, что сделать. Без воды. Верни строго JSON-массив строк "
                  "в том же порядке.\n\n" + payload)
        raw = llm_chat([{"role": "user", "content": prompt}], self.config.llm_key,
                       model=self.config.llm_model, base_url=self.config.llm_base_url)
        if raw:
            match = re.search(r"\[.*\]", raw, re.S)
            if match:
                try:
                    data = json.loads(match.group(0))
                    if isinstance(data, list) and len(data) >= len(messages):
                        return [str(value) for value in data[:len(messages)]]
                except ValueError:
                    pass
        return fallback

    def _show_ref_picker(self, chat_id: int, invoice, field: str) -> None:
        values = self._ref_values(field)
        if not values:
            hint = ("/project А123ВС77 Kia Rio — добавить машину" if field == "project"
                    else "/article Расходы на офис — добавить статью")
            self.send(chat_id, f"Справочник «{field}» пуст. {hint}", invoice["thread_id"])
            return
        prefix = "ipv" if field == "project" else "isv"
        keyboard = {"inline_keyboard": [
            [{"text": value, "callback_data": f"{prefix}:{invoice['id']}:{index}"}]
            for index, value in enumerate(values)
        ]}
        if invoice["message_id"]:
            try:
                self.tg.edit_message_text(chat_id, invoice["message_id"],
                                          self._invoice_card(invoice), reply_markup=keyboard)
                return
            except TelegramError as exc:
                print(f"[bot] ref picker: {exc}")
        self.send(chat_id, f"Выберите {field}:", invoice["thread_id"], reply_markup=keyboard)

    def _approve_invoice(self, callback, chat_id: int, invoice, label: str) -> None:
        project = (invoice["project"] or "").strip()
        article = (invoice["article"] or "").strip()
        if re.search(r"налог|фнс|енп", project, re.I):
            project = "АУП"
            self.store.update_invoice(invoice["id"], project=project)
        if project in ("", "уточнить"):
            self._answer(callback["id"], "Сначала укажите проект: АУП или машину")
            self._show_ref_picker(chat_id, invoice, "project")
            return
        if article in ("", "уточнить"):
            self._answer(callback["id"], "Укажите статью расходов: ЕНП, НДС, НДФЛ, взносы…")
            self._show_ref_picker(chat_id, invoice, "article")
            return
        payment_id = self.store.create_payment(invoice["id"], chat_id, invoice["amount"],
                                               project, article, label)
        self.store.decide_invoice(invoice["id"], "approved", label)
        invoice = self.store.invoice(invoice["id"])
        self._sync_invoice(invoice)
        payment = self.store.payment(payment_id)
        self._answer(callback["id"], f"Заявка {payment['number']} создана")
        self._refresh_invoice(invoice["id"], {"inline_keyboard": []})
        self.send(chat_id, self._payment_block(payment, invoice), invoice["thread_id"])

    def _payment_block(self, payment, invoice) -> str:
        kpp = f" · КПП {esc(invoice['kpp'])}" if invoice["kpp"] else ""
        supplier = (invoice["supplier"] or "").strip()
        inn = (invoice["inn"] or "").strip()
        if supplier.upper().startswith("ИНН "):
            receiver = f"{esc(supplier)}{kpp}"
        elif supplier:
            receiver = f"{esc(supplier)} · ИНН {esc(inn or '—')}{kpp}"
        else:
            receiver = f"ИНН {esc(inn or '—')}{kpp}"
        purpose = self._invoice_purpose(invoice) or "— не распознано"
        lines = [
            f"🧾 <b>Заявка на оплату № {esc(payment['number'])}</b>",
            f"Счёт № {esc(invoice['doc_no'] or 'б/н')} от {esc(invoice['doc_date'] or '—')}",
            f"Получатель: {receiver}",
            f"Р/с: <code>{esc(invoice['bank_account'] or 'уточнить')}</code>",
            f"Банк: {esc(invoice['bank_name'] or 'уточнить')}",
            f"БИК: <code>{esc(invoice['bik'] or 'уточнить')}</code> · К/с: <code>{esc(invoice['corr_account'] or 'уточнить')}</code>",
            f"Сумма: <b>{money(payment['amount'])}</b>",
            f"Проект: {esc(payment['project'])} · Статья: {esc(payment['article'] or '—')}",
            f"Назначение: {esc(purpose)}",
            "Статус: 🟡 заявка создана · передать в Контур",
        ]
        return "\n".join(lines)

    # ---------- платежи на согласование ----------

    def _payment_approval_card(self, row) -> str:
        try:
            items = json.loads(row["items_json"] or "[]")
        except (TypeError, ValueError):
            items = []
        title = "Платёж к подписанию" if row["status"] == "approved" else "Согласование платежа"
        lines = [f"🏦 <b>{title}</b> · {esc(row['number'])}",
                 f"<b>{money(row['amount'])}</b> — {esc(row['purpose'])}"]
        if row["counterparty"]:
            lines.append(f"Получатель: {esc(row['counterparty'])}")
        if row["kbk"]:
            lines.append(f"КБК <code>{esc(row['kbk'])}</code> · статус 01")
        project = row["project"] or ""
        article = row["article"] or ""
        if re.search(r"налог|фнс|енп", project, re.I):
            project = "АУП"
        if article.strip().lower() == "прибыль":
            article = "Налог на прибыль"
        lines.append("\n<b>Аналитика</b>")
        lines.append(f"• проект: <b>{esc(project)}</b>")
        lines.append(f"• статья: <b>{esc(article or '—')}</b>")
        lines.append("• контрагент: ФНС" if "ФНС" in (row["counterparty"] or "").upper() else "• контрагент: —")
        lines.append("\n<b>Состав платежа</b>")
        for index, item in enumerate(items, 1):
            lines.append(f"{index}. {esc(item.get('name', 'Платёж'))} — "
                         f"{money(item.get('amount'))} — {esc(item.get('article', '—'))}")
        lines.append(f"\n<b>Итого: {money(row['amount'])}</b>")
        status = row["status"]
        if status == "approved":
            lines.append(f"\n🟢 Согласовано · {esc(row['decided_by'] or '')} · {esc(row['decided_at'] or '')}")
        elif status == "rejected":
            lines.append(f"\n🔴 Отклонено · {esc(row['comment'] or row['decided_by'] or 'без причины')}")
        else:
            lines.append("\n🟡 На согласовании")
        if row["comment"]:
            lines.append(f"💬 {esc(row['comment'])}")
        lines.append("\n<i>Согласование в боте не подписывает и не отправляет платёж. Отправка — вручную в банке.</i>")
        return "\n".join(lines)

    def _payment_approval_keyboard(self, row) -> dict:
        if row["status"] == "pending":
            return {"inline_keyboard": [
                [{"text": "🟢 Согласовать", "callback_data": f"pa:{row['id']}"},
                 {"text": "🔴 Отклонить", "callback_data": f"pr:{row['id']}"}],
                [{"text": "💬 Комментарий", "callback_data": f"pc:{row['id']}"},
                 {"text": "✏️ Статья", "callback_data": f"ps:{row['id']}"},
                 {"text": "✏️ Проект", "callback_data": f"pp:{row['id']}"}],
            ]}
        # после решения платёж уже в заявках — редактирование аналитики не нужно
        return {"inline_keyboard": []}

    def _send_payment_approval(self, chat_id: int, thread_id, card: dict, created_by: str = "AI") -> bool:
        existing = self.store.find_pending_payment_approval(chat_id, thread_id, card["amount"], card["counterparty"])
        if existing:
            self._refresh_payment_approval(existing["id"])
            return True
        approval_id = self.store.create_payment_approval(
            chat_id, thread_id, card["amount"], card["counterparty"], card["purpose"],
            card["kbk"], card["project"], card["article"], card["items"], created_by,
        )
        row = self.store.payment_approval(approval_id)
        sent = self.send(chat_id, self._payment_approval_card(row), thread_id,
                         reply_markup=self._payment_approval_keyboard(row))
        if sent:
            self.store.set_payment_message(approval_id, sent["message_id"])
            return True
        return False

    def _refresh_payment_approval(self, approval_id: int) -> None:
        row = self.store.payment_approval(approval_id)
        if not row or not row["message_id"]:
            return
        try:
            self.tg.edit_message_text(row["chat_id"], row["message_id"],
                                      self._payment_approval_card(row),
                                      reply_markup=self._payment_approval_keyboard(row))
        except TelegramError as exc:
            print(f"[bot] edit payment approval: {exc}")

    def _callback_payment(self, callback, chat_id: int, parts: list, user: dict) -> None:
        try:
            approval_id = int(parts[1])
        except (IndexError, ValueError):
            return
        row = self.store.payment_approval(approval_id)
        if not row or row["chat_id"] != chat_id:
            self._answer(callback["id"], "Платёж не найден", show_alert=True)
            return
        action = parts[0]
        label = self._user_label(user)
        thread_id = row["thread_id"]
        if action == "pa":
            if row["status"] != "pending":
                self._answer(callback["id"], "Платёж уже обработан")
                return
            self.store.decide_payment_approval(approval_id, "approved", label)
            self._answer(callback["id"], "Согласовано")
            self._refresh_payment_approval(approval_id)
            self.send(chat_id, f"🟢 Платёж {esc(row['number'])} согласован. "
                               "Подписание и отправка — вручную в банке.", thread_id)
        elif action in ("pr", "pc", "ps"):
            field = {"pr": "reject_reason", "pc": "comment", "ps": "article"}[action]
            self.store.set_payment_pending(chat_id, thread_id, approval_id, field, user.get("id"))
            hint = {"pr": "причину отклонения", "pc": "комментарий", "ps": "новую статью"}[action]
            self._answer(callback["id"], f"Напишите {hint}")
            self.send(chat_id, f"✏️ Напишите {hint} для платежа {esc(row['number'])} одним сообщением.", thread_id)
        elif action == "pp":
            self.store.set_payment_pending(chat_id, thread_id, approval_id, "project", user.get("id"))
            self._answer(callback["id"], "Напишите новый проект")
            self.send(chat_id, f"✏️ Напишите новый проект для платежа {esc(row['number'])} одним сообщением.", thread_id)

    def _payment_pending_text(self, message: dict, text: str, thread_id) -> bool:
        chat_id = message["chat"]["id"]
        pp = self.store.payment_pending(chat_id, thread_id)
        if not pp:
            return False
        if pp["user_id"] and (message.get("from") or {}).get("id") != pp["user_id"]:
            return False
        row = self.store.payment_approval(int(pp["approval_id"]))
        if not row:
            self.store.clear_payment_pending(chat_id, thread_id)
            return False
        label = self._user_label(message.get("from") or {})
        field = pp["field"]
        if field == "reject_reason":
            self.store.decide_payment_approval(row["id"], "rejected", label, comment=text)
            self.send(chat_id, f"🔴 Платёж {esc(row['number'])} отклонён. Причина: {esc(text)}", thread_id)
        elif field == "comment":
            self.store.set_payment_comment(row["id"], text, label)
            self.send(chat_id, f"💬 Комментарий записан к платежу {esc(row['number'])}.", thread_id)
        elif field == "article":
            self.store.update_payment_approval(row["id"], article=text)
            self.store.add_ref("article", text)
            self.send(chat_id, f"✅ Статья изменена: <b>{esc(text)}</b>.", thread_id)
        elif field == "project":
            self.store.update_payment_approval(row["id"], project=text)
            self.store.add_ref("project", text)
            self.send(chat_id, f"✅ Проект изменён: <b>{esc(text)}</b>.", thread_id)
        self.store.clear_payment_pending(chat_id, thread_id)
        self._refresh_payment_approval(row["id"])
        return True

    def cmd_ai(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        if not self.config.ai_enabled:
            self.send(chat_id,
                      "🤖 ИИ не подключён.\n\n"
                      "1. platform.deepseek.com → API Keys → создать ключ.\n"
                      "2. Вписать в <code>.env</code>: <code>DEEPSEEK_API_KEY=sk-...</code>\n"
                      "3. Перезапустить: ./stop.sh && ./start.sh\n\n"
                      "Подойдёт и любой OpenAI-совместимый сервис: LLM_BASE_URL и LLM_MODEL.",
                      thread_id)
            return
        reply = llm_chat([{"role": "user", "content": "Ответь одним словом: работает"}],
                         self.config.llm_key, model=self.config.llm_model,
                         base_url=self.config.llm_base_url, timeout=30)
        if reply:
            mode = "🧪 Демо-ИИ (бесплатный сервис, данные уходят третьей стороне; договоры не анализирует)." \
                if self.config.ai_demo else "✅ ИИ подключён."
            self.send(chat_id, f"{mode}\n"
                               f"Модель: <code>{esc(self.config.llm_model)}</code>\n"
                               f"Адрес: <code>{esc(self.config.llm_base_url)}</code>\n"
                               f"Ответ модели: {esc(cut(reply, 100))}", thread_id)
        else:
            self.send(chat_id, "⚠️ Ключ есть, но запрос к модели не прошёл. Проверьте баланс и адрес.", thread_id)

    def cmd_payments(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        rows = self.store.payments(chat_id, 10)
        if not rows:
            self.send(chat_id, "Заявок на оплату пока нет.", thread_id)
            return
        lines = ["🧾 <b>Заявки на оплату</b>"]
        for payment in rows:
            invoice = self.store.invoice(payment["invoice_id"])
            supplier = invoice["supplier"] if invoice else "—"
            lines.append(f"• {esc(payment['number'])} · {money(payment['amount'])} · "
                         f"{esc(payment['project'])} · {esc(supplier or '')}")
        self.send(chat_id, "\n".join(lines), thread_id)

    # ---------- заявки на расход средств (ЗРС) ----------

    @staticmethod
    def _plural(count: int, one: str, few: str, many: str) -> str:
        number = abs(int(count)) % 100
        if 11 <= number <= 19:
            return many
        number %= 10
        if number == 1:
            return one
        if 2 <= number <= 4:
            return few
        return many

    def _zrs_count(self, count: int) -> str:
        return f"{count} {self._plural(count, 'заявка', 'заявки', 'заявок')}"

    @staticmethod
    def _zrs_kind(value: str | None) -> str:
        return ZRS_KIND_ALIASES.get((value or "").strip().lower(), "prepayment")

    @staticmethod
    def _zrs_kind_label(kind: str | None) -> str:
        return ZRS_KIND_LABELS.get(kind or "", kind or "—")

    @staticmethod
    def _zrs_date(due_date: str | None):
        text = (due_date or "").strip()
        if not text:
            return None
        for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
            try:
                return datetime.strptime(text[:10], fmt).date()
            except ValueError:
                continue
        return None

    @staticmethod
    def _zrs_due_text(due_date: str | None) -> str:
        text = (due_date or "").strip()
        if not text:
            return "не указан"
        for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
            try:
                return "до " + datetime.strptime(text[:10], fmt).strftime("%d.%m.%Y")
            except ValueError:
                continue
        return "до " + text

    def _zrs_parse_due(self, raw: str | None) -> str | None:
        text = (raw or "").strip().strip(".")
        if not text or text in ("-", "—", "нет"):
            return None
        for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d"):
            try:
                return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})", text)
        if match:
            try:
                return datetime(self.now().year, int(match.group(2)),
                                int(match.group(1))).strftime("%Y-%m-%d")
            except ValueError:
                return None
        return None

    def _zrs_economy(self, rows) -> dict:
        """Предварительная экономика по открытым заявкам (new/selected)."""
        today = self.now().date()
        now_sum = deferred_sum = overdue_sum = 0.0
        for row in rows:
            if row["status"] not in ("new", "selected"):
                continue
            amount = float(row["amount"] or 0)
            due = self._zrs_date(row["due_date"])
            if due and due < today:
                overdue_sum += amount
            if row["kind"] == "deferred" and due and due >= today:
                deferred_sum += amount
            else:
                now_sum += amount
        return {"now": now_sum, "deferred": deferred_sum, "overdue": overdue_sum}

    def _zrs_rows(self, chat_id: int) -> list:
        rows = list(self.store.expense_requests(chat_id, 200))
        rows.sort(key=lambda row: (0 if row["status"] in ("new", "selected") else 1,
                                   row["due_date"] or "9999-12-31", row["id"]))
        return rows

    def _zrs_lines(self, row) -> list[str]:
        head = [f"{ZRS_STATUS_EMOJI.get(row['status'], '⚪')} <b>{esc(row['number'])}</b>",
                esc(row["counterparty"] or "—")]
        if row["inn"]:
            head.append(f"ИНН <code>{esc(row['inn'])}</code>")
        head.append(f"<b>{money(row['amount'])}</b>")
        detail = [self._zrs_kind_label(row["kind"]),
                  "срок: " + self._zrs_due_text(row["due_date"]),
                  f"проект: {esc(row['project'] or '—')}",
                  f"статья: {esc(row['article'] or '—')}"]
        lines = [" · ".join(head), "   " + " · ".join(detail)]
        if row["purpose"]:
            lines.append(f"   Назначение: {esc(cut(row['purpose'], 100))}")
        return lines

    def _zrs_build_text(self, rows, limit: int) -> str:
        now = self.now()
        total = sum(float(row["amount"] or 0) for row in rows)
        selected = [row for row in rows if row["status"] == "selected"]
        selected_total = sum(float(row["amount"] or 0) for row in selected)
        economy = self._zrs_economy(rows)
        shown = rows[:limit]
        hidden = len(rows) - len(shown)
        lines = [f"📋 <b>Реестр заявок на расход средств</b> · {now:%d.%m.%Y}",
                 f"Всего: {self._zrs_count(len(rows))} на <b>{money(total)}</b>"]
        if selected:
            lines.append(f"Выбрано: {self._zrs_count(len(selected))} "
                         f"на <b>{money(selected_total)}</b>")
        else:
            lines.append("Выбрано: — отметьте галочками ⬜ кнопки ниже")
        lines.append("")
        for row in shown:
            lines.extend(self._zrs_lines(row))
        if hidden:
            lines.append(f"…и ещё {hidden} — показаны первые {limit}.")
        lines.append("")
        lines.append(f"К оплате сейчас: <b>{money(economy['now'])}</b> · "
                     f"Отсрочка: {money(economy['deferred'])} · "
                     f"Просрочено: {money(economy['overdue'])} "
                     "(входит в «к оплате сейчас»)")
        lines.append(f"<b>Итого: {self._zrs_count(len(rows))} на {money(total)}</b>")
        if selected:
            lines.append(f"К оплате по выбранным: <b>{money(selected_total)}</b>")
        return "\n".join(lines)

    def _zrs_buttons(self, shown) -> list[list[dict]]:
        buttons, line = [], []
        for row in shown:
            if row["status"] not in ("new", "selected"):
                continue
            mark = "✅" if row["status"] == "selected" else "⬜"
            line.append({"text": f"{mark} {row['number']}",
                         "callback_data": f"zt:{row['id']}"})
            if len(line) == 2:
                buttons.append(line)
                line = []
        if line:
            buttons.append(line)
        buttons.append([{"text": "✅ Выбрать все", "callback_data": "za:0"},
                        {"text": "⬜ Снять выбор", "callback_data": "zc:0"}])
        buttons.append([{"text": "📋 Сформировать реестр на оплату", "callback_data": "zr:0"}])
        buttons.append([{"text": "➕ Добавить заявку", "callback_data": "zn:0"},
                        {"text": "🗂 Реестры в банк", "callback_data": "ru:0"}])
        return buttons

    def _zrs_screen(self, chat_id: int):
        rows = self._zrs_rows(chat_id)
        if not rows:
            return (("📋 <b>Реестр заявок на расход средств</b>\n\n"
                     "Заявок пока нет. Добавьте одну:\n/zrs_add\n\n" + ZRS_TEMPLATE),
                    {"inline_keyboard": [[
                        {"text": "➕ Добавить заявку", "callback_data": "zn:0"}]]})
        limit = ZRS_LIMIT
        text = ""
        for candidate in (ZRS_LIMIT, 12, 10, 8, 6, 4, 2, 1):
            text = self._zrs_build_text(rows, candidate)
            limit = candidate
            if len(text) <= 3800:
                break
        return text, {"inline_keyboard": self._zrs_buttons(rows[:limit])}

    def _zrs_refresh(self, chat_id: int, message_id) -> None:
        if not message_id:
            return
        text, keyboard = self._zrs_screen(chat_id)
        try:
            self.tg.edit_message_text(chat_id, message_id, text, reply_markup=keyboard)
        except TelegramError as exc:
            if exc.code != 400:
                print(f"[bot] edit zrs: {exc}")

    def _zrs_request_card(self, request) -> str:
        lines = [f"✅ Заявка <b>{esc(request['number'])}</b> создана",
                 "Контрагент: " + esc(request["counterparty"] or "—")
                 + (f" · ИНН <code>{esc(request['inn'])}</code>" if request["inn"] else ""),
                 f"Сумма: <b>{money(request['amount'])}</b> · "
                 f"{self._zrs_kind_label(request['kind'])}",
                 f"Срок: {self._zrs_due_text(request['due_date'])}",
                 f"Проект: {esc(request['project'] or '—')} · "
                 f"Статья: {esc(request['article'] or '—')}"]
        if request["purpose"]:
            lines.append(f"Назначение: {esc(cut(request['purpose'], 300))}")
        lines.append(f"Статус: {ZRS_STATUS_EMOJI.get(request['status'], '⚪')} новая — "
                     "отметьте галочкой в /zrs, чтобы включить в реестр на оплату.")
        return "\n".join(lines)

    def _parse_zrs_line(self, raw: str) -> dict | None:
        parts = [part.strip() for part in re.split(r"[;\n]", raw or "")]
        while len(parts) > 2 and not parts[-1]:
            parts.pop()
        if len(parts) < 2 or not parts[0]:
            return None
        amount = _amount(parts[1])
        if not amount or amount <= 0:
            return None
        rest = parts[2:]
        inn = None
        for index, part in enumerate(rest):
            digits = part.replace(" ", "")
            if re.fullmatch(r"\d{10}|\d{12}", digits):
                inn = digits
                rest = rest[:index] + rest[index + 1:]
                break

        def pick(index: int) -> str | None:
            return rest[index].strip() if index < len(rest) and rest[index].strip() else None

        return {
            "counterparty": parts[0],
            "amount": round(amount, 2),
            "purpose": pick(0),
            "project": pick(1) or "уточнить",
            "article": pick(2) or "уточнить",
            "kind": self._zrs_kind(pick(3)) if pick(3) else "prepayment",
            "due_date": self._zrs_parse_due(pick(4)),
            "inn": inn,
        }

    def _zrs_create_from_line(self, chat_id: int, thread_id, raw: str, label: str) -> int | None:
        parsed = self._parse_zrs_line(raw)
        if not parsed:
            return None
        request_id = self.store.add_expense_request(
            chat_id, thread_id, parsed["counterparty"], parsed["amount"],
            purpose=parsed["purpose"], project=parsed["project"],
            article=parsed["article"], kind=parsed["kind"],
            due_date=parsed["due_date"], inn=parsed["inn"], created_by=label)
        self.send(chat_id, self._zrs_request_card(self.store.expense_request(request_id)),
                  thread_id)
        return request_id

    def _zrs_add_prompt(self, chat_id: int, thread_id, user: dict) -> None:
        self.store.set_zrs_pending(chat_id, thread_id, "request", None, "add",
                                   (user or {}).get("id"))
        self.send(chat_id, "➕ <b>Новая заявка на расход средств</b>\n\n" + ZRS_TEMPLATE
                  + "\n\nПришлите одну строку ответом в эту тему.", thread_id)

    def cmd_zrs(self, message: dict, _args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        text, keyboard = self._zrs_screen(chat_id)
        self.send(chat_id, text, thread_id, reply_markup=keyboard)

    def cmd_zrs_add(self, message: dict, args: str, thread_id) -> None:
        chat_id = message["chat"]["id"]
        user = message.get("from") or {}
        if args:
            if not self._zrs_create_from_line(chat_id, thread_id, args,
                                              self._user_label(user)):
                self.send(chat_id, "⚠️ Не разобрал строку — заявка не создана.\n\n"
                                   + ZRS_TEMPLATE, thread_id)
            return
        self._zrs_add_prompt(chat_id, thread_id, user)

    def cmd_registers(self, message: dict, _args: str, thread_id) -> None:
        self._send_registers(message["chat"]["id"], thread_id)

    # ---------- реестры на оплату в банке ----------

    @staticmethod
    def _zrs_moment(value: str | None):
        text = (value or "").strip()
        if not text:
            return None
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None

    @staticmethod
    def _register_items(register) -> list[dict]:
        if not register:
            return []
        try:
            items = json.loads(register["requests_json"] or "[]")
        except (TypeError, ValueError):
            return []
        return items if isinstance(items, list) else []

    def _register_card(self, register) -> str:
        items = self._register_items(register)
        status = register["status"]
        created_at = self._zrs_moment(register["created_at"])
        created = created_at.strftime("%d.%m.%Y") if created_at else (register["created_at"] or "")[:10]
        decided_at = self._zrs_moment(register["decided_at"])
        decided = decided_at.strftime("%d.%m.%Y %H:%M") if decided_at else (register["decided_at"] or "")
        lines = [f"📋 <b>Реестр на оплату {esc(register['number'])}</b> · {esc(created)}",
                 f"Статус: {ZRS_REGISTER_EMOJI.get(status, '🟡')} "
                 f"{ZRS_REGISTER_LABELS.get(status, status)}"]
        lines.append("")
        shown = items[:15]
        for index, item in enumerate(shown, 1):
            lines.append(
                f"{index}. <b>{esc(item.get('number') or '—')}</b> · "
                f"{esc(item.get('counterparty') or '—')} · "
                f"{money(item.get('amount'))} · {self._zrs_kind_label(item.get('kind'))} · "
                f"{esc(item.get('project') or '—')}/{esc(item.get('article') or '—')}")
            if item.get("purpose"):
                lines.append(f"    {esc(cut(item.get('purpose') or '', 100))}")
        if len(items) > len(shown):
            lines.append(f"…и ещё {len(items) - len(shown)}.")
        lines.append("")
        lines.append(f"<b>Итого: {self._zrs_count(len(items))} "
                     f"на {money(register['total'])}</b>")
        if status == "approved":
            lines.append(f"\n🟢 Согласован · {esc(register['decided_by'] or '')} · "
                         f"{esc(decided)}")
            lines.append("Можно оплачивать в банке вручную.")
        elif status == "rejected":
            lines.append(f"\n🔴 Отклонён · {esc(register['comment'] or 'без причины')}")
            lines.append("Заявки вернулись в список — можно пересобрать реестр.")
        elif status == "paid":
            lines.append(f"\n💰 Оплачен · {esc(register['decided_by'] or '')} · "
                         f"{esc(decided)}")
        else:
            lines.append("\n🟡 На согласовании. Оплата — только после согласования, "
                         "вручную в банке.")
        lines.append("\n<i>Бот не отправляет платёж и не подписывает документы.</i>")
        return "\n".join(lines)

    def _register_keyboard(self, register) -> dict:
        if register["status"] == "pending":
            return {"inline_keyboard": [[
                {"text": "🟢 Согласовать", "callback_data": f"ra:{register['id']}"},
                {"text": "🔴 Отклонить", "callback_data": f"rr:{register['id']}"}]]}
        if register["status"] == "approved":
            return {"inline_keyboard": [[
                {"text": "💰 Отметить оплаченным", "callback_data": f"rp:{register['id']}"}]]}
        return {"inline_keyboard": []}

    def _refresh_register(self, register_id: int, chat_id: int) -> None:
        register = self.store.payment_register(register_id)
        if not register or not register["message_id"]:
            return
        try:
            self.tg.edit_message_text(chat_id, register["message_id"],
                                      self._register_card(register),
                                      reply_markup=self._register_keyboard(register))
        except TelegramError as exc:
            if exc.code != 400:
                print(f"[bot] edit register: {exc}")

    def _send_register_card(self, chat_id: int, thread_id, register_id: int) -> None:
        register = self.store.payment_register(register_id)
        if not register or register["chat_id"] != chat_id:
            self.send(chat_id, "Реестр не найден.", thread_id)
            return
        sent = self.send(chat_id, self._register_card(register), thread_id,
                         reply_markup=self._register_keyboard(register))
        if sent:
            self.store.set_register_message(register_id, sent["message_id"])

    def _send_registers(self, chat_id: int, thread_id) -> None:
        rows = self.store.registers(chat_id, 15)
        if not rows:
            self.send(chat_id, "Реестров на оплату пока нет. "
                               "Сформируйте: /zrs → «📋 Сформировать реестр на оплату».", thread_id)
            return
        lines = ["🗂 <b>Реестры на оплату в банке</b>"]
        keyboard = []
        for row in rows:
            lines.append(f"{ZRS_REGISTER_EMOJI.get(row['status'], '🟡')} "
                         f"<b>{esc(row['number'])}</b> · {esc((row['created_at'] or '')[:10])} · "
                         f"{money(row['total'])} · {self._zrs_count(len(self._register_items(row)))} · "
                         f"{ZRS_REGISTER_LABELS.get(row['status'], row['status'])}")
            keyboard.append([{
                "text": f"{ZRS_REGISTER_EMOJI.get(row['status'], '🟡')} {row['number']}",
                "callback_data": f"rv:{row['id']}"}])
        self.send(chat_id, "\n".join(lines), thread_id,
                  reply_markup={"inline_keyboard": keyboard})

    def _create_register(self, chat_id: int, thread_id, selected, label: str) -> int | None:
        try:
            register_id = self.store.create_payment_register(
                chat_id, thread_id, [row["id"] for row in selected], label)
        except ValueError as exc:
            self.send(chat_id, f"⚠️ Реестр не создан: {esc(str(exc))}", thread_id)
            return None
        register = self.store.payment_register(register_id)
        total = sum(float(row["amount"] or 0) for row in selected)
        sent = self.send(chat_id, self._register_card(register), thread_id,
                         reply_markup=self._register_keyboard(register))
        if sent:
            self.store.set_register_message(register_id, sent["message_id"])
        # карточка реестра выше уже содержит всё и кнопки согласования —
        # отдельное сообщение без кнопок только путает
        return register_id

    def _zrs_pending_text(self, message: dict, text: str, thread_id) -> bool:
        chat_id = message["chat"]["id"]
        chat = message.get("chat") or {}
        user = message.get("from") or {}
        pending = self.store.zrs_pending(chat_id, thread_id)
        if not pending or not text:
            return False
        if not self._allowed(chat_id, chat.get("type"), user.get("id")):
            return False
        if pending["user_id"] and user.get("id") != pending["user_id"]:
            return False
        label = self._user_label(user)
        if pending["kind"] == "request":
            if self._zrs_create_from_line(chat_id, thread_id, text, label):
                self.store.clear_zrs_pending(chat_id, thread_id)
            else:
                self.send(chat_id, "⚠️ Не разобрал строку — заявка не создана.\n\n"
                                   + ZRS_TEMPLATE, thread_id)
            return True
        register = self.store.payment_register(int(pending["ref_id"] or 0))
        if not register or register["chat_id"] != chat_id:
            self.store.clear_zrs_pending(chat_id, thread_id)
            return False
        self.store.clear_zrs_pending(chat_id, thread_id)
        if register["status"] != "pending":
            self.send(chat_id, "Реестр уже обработан — причина не записана.", thread_id)
            return True
        self.store.decide_register(register["id"], "rejected", label, comment=text)
        self._refresh_register(register["id"], chat_id)
        self.send(chat_id, f"🔴 Реестр {esc(register['number'])} отклонён. "
                           f"Причина: {esc(text)}. Заявки вернулись в список и доступны "
                           "для нового реестра.", thread_id)
        return True

    def _callback_zrs(self, callback, chat_id: int, parts: list, user: dict, chat: dict) -> None:
        if not self._allowed(chat_id, chat.get("type"), user.get("id")):
            self._answer(callback["id"], "Нет доступа", show_alert=True)
            return
        action = parts[0]
        message = callback.get("message") or {}
        thread_id = message.get("message_thread_id")
        message_id = message.get("message_id")
        try:
            ref_id = int(parts[1]) if len(parts) > 1 and parts[1] else 0
        except ValueError:
            ref_id = 0
        label = self._user_label(user)

        if action == "zn":
            self._zrs_add_prompt(chat_id, thread_id, user)
            self._answer(callback["id"], "Формат отправлен")
            return
        if action == "ru":
            self._send_registers(chat_id, thread_id)
            self._answer(callback["id"], "Реестры")
            return
        if action in ("zt", "za", "zc", "zr"):
            if action == "zt":
                request = self.store.expense_request(ref_id)
                if not request or request["chat_id"] != chat_id:
                    self._answer(callback["id"], "Заявка не найдена", show_alert=True)
                    return
                new_status = self.store.toggle_request(ref_id)
                if new_status is None:
                    self._answer(callback["id"], "Заявка уже в реестре или оплачена",
                                 show_alert=True)
                    self._zrs_refresh(chat_id, message_id)
                    return
                self._answer(callback["id"],
                             "✅ Отмечена для реестра" if new_status == "selected"
                             else "⬜ Выбор снят")
            elif action in ("za", "zc"):
                changed = self.store.select_requests(chat_id, action == "za")
                self._answer(callback["id"],
                             f"Отмечено: {changed}" if action == "za" else f"Снято: {changed}")
            else:
                selected = self.store.selected_requests(chat_id)
                if not selected:
                    self._answer(callback["id"],
                                 "Сначала отметьте заявки галочками ⬜", show_alert=True)
                    return
                self._create_register(chat_id, thread_id, selected, label)
                self._answer(callback["id"], "Реестр сформирован")
            self._zrs_refresh(chat_id, message_id)
            return

        if action == "rv":
            self._send_register_card(chat_id, thread_id, ref_id)
            self._answer(callback["id"], "Реестр")
            return
        register = self.store.payment_register(ref_id)
        if not register or register["chat_id"] != chat_id:
            self._answer(callback["id"], "Реестр не найден", show_alert=True)
            return
        if action == "ra":
            if register["status"] != "pending":
                self._answer(callback["id"], "Реестр уже обработан", show_alert=True)
                return
            self.store.decide_register(ref_id, "approved", label)
            self._answer(callback["id"], "Согласовано")
            self._refresh_register(ref_id, chat_id)
            self.send(chat_id,
                      f"🟢 <b>Реестр {esc(register['number'])} согласован, "
                      f"можно оплачивать в банке.</b>\n"
                      f"Итого: <b>{money(register['total'])}</b> · "
                      f"{self._zrs_count(len(self._register_items(register)))}. "
                      "Оплата — вручную в банке, бот ничего не отправляет и не подписывает.",
                      thread_id)
        elif action == "rr":
            if register["status"] != "pending":
                self._answer(callback["id"], "Реестр уже обработан", show_alert=True)
                return
            self.store.set_zrs_pending(chat_id, thread_id, "register", ref_id,
                                       "reject_reason", user.get("id"))
            self._answer(callback["id"], "Напишите причину")
            self.send(chat_id, f"🔴 Причина отклонения реестра {esc(register['number'])}: "
                               "напишите одним сообщением.", thread_id)
        elif action == "rp":
            if register["status"] != "approved":
                self._answer(callback["id"], "Сначала согласуйте реестр", show_alert=True)
                return
            self.store.decide_register(ref_id, "paid", label)
            self._answer(callback["id"], "Отмечено оплаченным")
            self._refresh_register(ref_id, chat_id)
            self.send(chat_id, f"💰 Реестр {esc(register['number'])} отмечен оплаченным. "
                               "Заявки переведены в статус «оплачено».", thread_id)

    # ---------- договор ----------

    def _handle_contract(self, message: dict, text: str, thread_id, doc_id: int,
                         file_name: str | None = None) -> None:
        chat_id = message["chat"]["id"]
        parsed = parse_contract(text)
        review = None
        if self.config.ai_enabled and not self.config.ai_demo:
            review = self._llm_contract(text)
        if review:
            parsed["summary"] = review.get("summary")
            parsed["findings"] = review.get("findings") or []
            if review.get("verdict"):
                parsed["verdict"] = review["verdict"]
        user = message.get("from") or {}
        file_name = file_name or self._file_name_from_message(message)
        review_id = self.store.add_review(chat_id, thread_id, message.get("message_id"),
                                          file_name, parsed["verdict"],
                                          json_summary(parsed), self._user_label(user))
        if thread_id and not self.store.topic(chat_id, thread_id):
            self.store.set_topic(chat_id, thread_id, TOPIC_NAMES["contracts"], "contracts")
        self.send(chat_id, self._contract_report(parsed, file_name), thread_id,
                  reply_markup=self._contract_keyboard(review_id))

    def _contract_report(self, parsed: dict, file_name: str) -> str:
        lines = [f"📄 <b>Договор: {esc(file_name)}</b>",
                 f"Вердикт: {parsed['verdict']}"]
        if parsed.get("parties"):
            lines.append("Стороны: " + "; ".join(esc(party) for party in parsed["parties"]))
        if parsed.get("price"):
            lines.append(f"Цена: {esc(parsed['price'])}")
        if parsed.get("summary"):
            lines.append(f"\n{esc(cut(parsed['summary'], 700))}")
        if parsed.get("findings"):
            lines.append("\n<b>Замечания</b>")
            for item in parsed["findings"][:7]:
                lines.append(f"• {esc(str(item))}")
        if parsed.get("missing"):
            lines.append("\n<b>Не найдено в тексте</b>")
            lines.append(", ".join(esc(item) for item in parsed["missing"][:10]))
        lines.append("\n<i>Проверено ботом по чек-листу, нужна виза юриста.</i>")
        return "\n".join(lines)

    @staticmethod
    def _file_name_from_message(message: dict) -> str:
        document = message.get("document") or {}
        return document.get("file_name") or f"файл {message.get('message_id')}"

    def _llm_contract(self, text: str) -> dict | None:
        prompt = (
            "Ты юрист ООО «Результат». Справочно: с 1 января 2026 года основная ставка "
            "НДС в РФ — 22% (не 20%); 22% в договоре — норма, не ошибка. "
            "Проверь проект договора по чек-листу: стороны и "
            "полномочия, предмет, цена и НДС, сроки, оплата и аванс, ответственность и "
            "штрафы (симметричны ли), приёмка, расторжение, подсудность, форс-мажор, "
            "персональные данные, конфиденциальность, антикоррупционная оговорка, права "
            "на результат, налоговые риски. Верни строго JSON: "
            '{"verdict":"🟢|🟡|🔴","summary":"3-5 строк","findings":["пункт — риск — что сделать"]}. '
            "Только факты из текста, ничего не выдумывай.\n\nТекст договора:\n" + text[:15000]
        )
        raw = llm_chat([{"role": "user", "content": prompt}], self.config.llm_key,
                       model=self.config.llm_model, base_url=self.config.llm_base_url)
        if not raw:
            return None
        match = re.search(r"\{.*\}", raw, re.S)
        if not match:
            return None
        try:
            import json
            return json.loads(match.group(0))
        except ValueError:
            return None

    @staticmethod
    def _contract_keyboard(review_id: int) -> dict:
        return {"inline_keyboard": [[
            {"text": "🟢 Согласовать", "callback_data": f"cd:{review_id}:a"},
            {"text": "🟡 На доработку", "callback_data": f"cd:{review_id}:d"},
            {"text": "🔴 Отклонить", "callback_data": f"cd:{review_id}:x"},
        ]]}

    # ---------- неизвестный документ ----------

    def _document(self, doc_id: int):
        return self.store.document(doc_id)

    # ---------- кнопки ----------

    def on_callback(self, callback: dict) -> None:
        data = callback.get("data") or ""
        message = callback.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        user = callback.get("from") or {}
        if not chat_id or ":" not in data:
            return
        parts = data.split(":")
        action = parts[0]

        if action in ZRS_CALLBACKS:
            self._callback_zrs(callback, chat_id, parts, user, chat)
            return
        if not self._topic_allowed(chat, message.get("message_thread_id")):
            return

        if action == "kd":
            self._callback_kind(callback, chat_id, parts, user)
        elif action in ("ia", "ir", "ip", "is", "ipv", "isv"):
            self._callback_invoice(callback, chat_id, parts, user)
        elif action == "cd":
            self._callback_contract(callback, chat_id, parts, user)
        elif action in ("pa", "pr", "pc", "ps", "pp"):
            self._callback_payment(callback, chat_id, parts, user)
        elif action == "pay":
            self._callback_payroll(callback, chat_id, parts, user)
        elif action in ("done", "snooze", "del"):
            self._callback_task(callback, chat_id, parts, user)

    def _answer(self, callback_id, text=None, show_alert=False) -> None:
        try:
            self.tg.answer_callback(callback_id, text, show_alert)
        except TelegramError as exc:
            if exc.code != 400:
                print(f"[bot] answerCallback: {exc}")

    def _callback_task(self, callback, chat_id, parts, user):
        try:
            task_id = int(parts[1])
        except ValueError:
            return
        row, error = self._task_and_permission(chat_id, str(task_id), user)
        if error:
            self._answer(callback["id"], error, show_alert=True)
            return
        now = self.now()
        message = callback.get("message") or {}
        if parts[0] == "done":
            self.store.complete_task(task_id)
            self._answer(callback["id"], "Задача закрыта")
            self._edit_task_message(chat_id, message.get("message_id"), task_id, now)
        elif parts[0] == "snooze":
            new_due = self.store.snooze_task(task_id, days=1)
            self._answer(callback["id"], f"Перенесено на {human_when(new_due, now)}")
            self._edit_task_message(chat_id, message.get("message_id"), task_id, now)
        elif parts[0] == "del":
            self.store.delete_task(task_id)
            self._answer(callback["id"], "Удалено")
            try:
                self.tg.edit_message_text(chat_id, message["message_id"],
                                          f"🗑 Задача #{task_id} удалена", reply_markup={"inline_keyboard": []})
            except TelegramError:
                pass

    def _callback_invoice(self, callback, chat_id, parts, user) -> None:
        action = parts[0]
        try:
            invoice_id = int(parts[1])
        except ValueError:
            return
        invoice = self.store.invoice(invoice_id)
        if not invoice or invoice["chat_id"] != chat_id:
            self._answer(callback["id"], "Счёт не найден", show_alert=True)
            return
        label = self._user_label(user)
        thread_id = invoice["thread_id"]

        if action == "ia":
            if invoice["status"] != "pending":
                self._answer(callback["id"], "Счёт уже обработан")
                return
            self._approve_invoice(callback, chat_id, invoice, label)
        elif action == "ir":
            if invoice["status"] != "pending":
                self._answer(callback["id"], "Счёт уже обработан")
                return
            existing = self.store.pending(chat_id, thread_id)
            if existing and existing["invoice_id"] == invoice_id and existing["field"] == "reject_reason":
                self._answer(callback["id"], "Причина уже запрошена")
                return
            self.store.set_pending(chat_id, thread_id, invoice_id, "reject_reason", user.get("id"))
            self._answer(callback["id"], "Напишите причину ответом на карточку")
            self.send(chat_id, f"🔴 Причина отклонения счёта #{invoice_id}: напишите одним сообщением "
                               f"в этой теме.", thread_id)
        elif action in ("ip", "is"):
            field = "project" if action == "ip" else "article"
            if self.store.refs(field, 8):
                self._show_ref_picker(chat_id, invoice, field)
                self._answer(callback["id"], "Выберите из справочника")
            else:
                self.store.set_pending(chat_id, thread_id, invoice_id, field, user.get("id"))
                hint = "проект" if field == "project" else "статью расходов"
                self._answer(callback["id"], f"Напишите {hint} ответом")
                self.send(chat_id, f"✏️ Напишите {hint} для счёта #{invoice_id} одним сообщением.", thread_id)
        elif action in ("ipv", "isv"):
            field = "project" if action == "ipv" else "article"
            values = self._ref_values(field)
            try:
                value = values[int(parts[2])]
            except (ValueError, IndexError):
                self._answer(callback["id"], "Значение не найдено", show_alert=True)
                return
            self.store.update_invoice(invoice_id, **{field: value})
            invoice = self.store.invoice(invoice_id)
            self._sync_invoice(invoice)
            self._answer(callback["id"], f"Записано: {value}")
            self._refresh_invoice(invoice_id, self._invoice_keyboard(invoice_id))
            if field == "project" and (invoice["article"] or "").strip() in ("", "уточнить"):
                self._show_ref_picker(chat_id, invoice, "article")
                self.send(chat_id, "Выберите статью расходов.", thread_id)
            else:
                self.send(chat_id, f"Записано: <b>{esc(value)}</b>. Теперь нажмите 🟢 Согласовать.", thread_id)

    def _callback_contract(self, callback, chat_id, parts, user) -> None:
        try:
            review_id = int(parts[1])
        except (IndexError, ValueError):
            return
        decision = {"a": "🟢 согласован", "d": "🟡 на доработку", "x": "🔴 отклонён"}.get(parts[2], "принято")
        self._answer(callback["id"], decision)
        message = callback.get("message") or {}
        try:
            self.tg.edit_message_text(
                chat_id, message["message_id"],
                (message.get("text") or "") + f"\n\n<b>Решение:</b> {decision} · "
                f"{esc(self._user_label(user))}",
                reply_markup={"inline_keyboard": []},
            )
        except TelegramError as exc:
            print(f"[bot] contract edit: {exc}")

    def _callback_kind(self, callback, chat_id, parts, user) -> None:
        try:
            doc_id = int(parts[1])
        except (IndexError, ValueError):
            return
        kind = parts[2]
        document = self.store.document(doc_id)
        if not document:
            self._answer(callback["id"], "Файл не найден", show_alert=True)
            return
        text = document["text"] or ""
        thread_id = document["thread_id"]
        message = callback.get("message") or {}
        pseudo = {
            "chat": message.get("chat") or {"id": chat_id},
            "message_thread_id": thread_id,
            "message_id": document["message_id"],
            "from": user,
            "caption": document["caption"],
        }
        self._answer(callback["id"], "Принято")
        self._edit_plain(chat_id, message.get("message_id"), "📎 Файл: " + (document["file_name"] or ""))
        if kind == "inv":
            if len(text.strip()) >= 80:
                self._handle_invoice(pseudo, text, thread_id, doc_id)
            else:
                self.send(chat_id, "Текст не распознался — пришлите счёт PDF, DOCX или лучшим сканом.", thread_id)
        elif kind == "con":
            if len(text.strip()) >= 80:
                self._handle_contract(pseudo, text, thread_id, doc_id, document["file_name"])
            else:
                self.send(chat_id, "Текст не распознался — пришлите договор PDF или DOCX.", thread_id)
        else:
            self.send(chat_id, "Ок, оставил как документ.", thread_id)

    def _edit_plain(self, chat_id, message_id, text) -> None:
        try:
            self.tg.edit_message_text(chat_id, message_id, esc(text), reply_markup={"inline_keyboard": []})
        except TelegramError:
            pass

    # ---------- ввод в ответ на кнопку ----------

    def _pending_text(self, message: dict, text: str, thread_id) -> bool:
        chat_id = message["chat"]["id"]
        if not text:
            return False
        row = self.store.pending(chat_id, thread_id)
        if not row:
            return False
        if row["user_id"] and (message.get("from") or {}).get("id") != row["user_id"]:
            return False
        invoice = self.store.invoice(row["invoice_id"])
        if not invoice:
            self.store.clear_pending(chat_id, thread_id)
            return False
        user = message.get("from") or {}
        label = self._user_label(user)
        if row["field"] == "reject_reason":
            self.store.decide_invoice(invoice["id"], "rejected", label, reason=text)
            invoice = self.store.invoice(invoice["id"])
            self._sync_invoice(invoice)
            self.send(chat_id, f"🔴 Счёт #{invoice['id']} отклонён. Причина: {esc(text)}", thread_id)
            self._refresh_invoice(invoice["id"], {"inline_keyboard": []})
        elif row["field"] in ("project", "article"):
            self.store.update_invoice(invoice["id"], **{row["field"]: text})
            self.store.add_ref(row["field"], text)
            invoice = self.store.invoice(invoice["id"])
            self._sync_invoice(invoice)
            self._refresh_invoice(invoice["id"], self._invoice_keyboard(invoice["id"]))
            if row["field"] == "project" and (invoice["article"] or "").strip() in ("", "уточнить"):
                self._show_ref_picker(chat_id, invoice, "article")
                self.send(chat_id, "Выберите статью расходов.", thread_id)
            else:
                self.send(chat_id, f"✅ Записано: <b>{esc(text)}</b>. Нажмите 🟢 Согласовать.", thread_id)
        self.store.clear_pending(chat_id, thread_id)
        return True

    # ---------- задачи-кнопки ----------

    def _edit_task_message(self, chat_id: int, message_id, task_id: int, now: datetime) -> None:
        row = self.store.task(task_id)
        if not row or not message_id:
            return
        try:
            self.tg.edit_message_text(chat_id, message_id, task_card(row, now, with_buttons=False),
                                      reply_markup={"inline_keyboard": []})
        except TelegramError as exc:
            print(f"[bot] edit task: {exc}")

    @staticmethod
    def _task_keyboard(task_id: int) -> dict:
        return {"inline_keyboard": [[
            {"text": "✅ Готово", "callback_data": f"done:{task_id}"},
            {"text": "⏰ +1 день", "callback_data": f"snooze:{task_id}"},
            {"text": "🗑 Удалить", "callback_data": f"del:{task_id}"},
        ]]}

    # ---------- сводка ----------

    def build_digest(self, chat_id: int, weekly: bool = False) -> str:
        now = self.now()
        rows = self.store.open_tasks(chat_id, 300)
        overdue, today = [], []
        for row in rows:
            if not row["due_at"]:
                continue
            due = parse_iso(row["due_at"])
            if due < now:
                overdue.append(row)
            elif due.date() == now.date():
                today.append(row)
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        documents = self.store.documents_since(chat_id, midnight)
        title = "Недельная сводка" if weekly else "Сводка"
        lines = [f"📋 <b>{title} · {now:%d.%m.%Y}</b>",
                 f"Открытых задач: {len(rows)} · просрочено: {len(overdue)} · на сегодня: {len(today)}"]
        if overdue:
            lines.append("\n⚠️ <b>Просрочено</b>")
            lines += ["• " + task_list([row], now).lstrip("• ") for row in overdue[:7]]
        if today:
            lines.append("\n🔥 <b>На сегодня</b>")
            lines += ["• " + task_list([row], now).lstrip("• ") for row in today[:7]]
        if not overdue and not today:
            lines.append("\nНа сегодня и просрочку задач нет 👍")
        lines.append(f"\n📁 Новых документов за сутки: {documents}")
        invoices = self.store.invoices(chat_id, 50)
        pending = [row for row in invoices if row["status"] == "pending"]
        if pending:
            lines.append(f"🧾 Счетов на согласовании: {len(pending)}")
        if weekly:
            done = self.store.completed_since(chat_id, now - timedelta(days=7))
            lines.append(f"✅ Закрыто за неделю: {len(done)}")
        return "\n".join(lines)

    # ---------- вспомогательное ----------

    SEND_EXT = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
                ".txt", ".md", ".csv", ".jpg", ".jpeg", ".png", ".webp")
    FIND_STOP = {"файл", "файлы", "найди", "найти", "покажи", "мне", "нужен", "нужны",
                 "за", "по", "и", "в", "на", "с", "от", "для"}

    def _find_files(self, query: str) -> list[dict]:
        """Поиск по имени, содержимому и дате. Возвращает [{rel, path, score, send, ...}]."""
        since, until, cleaned = self._date_window(query)
        words = [word for word in re.split(r"\s+", cleaned) if len(word) > 2
                 and word not in self.FIND_STOP]
        root = self.config.root_dir
        found: dict[str, dict] = {}

        skip = {".git", "data", "__pycache__", ".venv", "node_modules", "libs", "bin", "тест"}
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
            for name in filenames:
                if name.startswith("."):
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, root)
                low = rel.lower().replace("ё", "е")
                path_hit = bool(words) and all(word in low for word in words)
                any_hit = bool(words) and any(word in low for word in words)
                if words and not (path_hit or any_hit):
                    continue
                try:
                    mtime = datetime.fromtimestamp(os.path.getmtime(path), tz=self.now().tzinfo)
                except OSError:
                    continue
                if since and not (since <= mtime <= (until or self.now())):
                    continue
                score = 5 if path_hit else (1 if any_hit else 0)
                found[rel] = {"rel": rel, "path": path, "score": score, "mtime": mtime,
                              "content": False, "path_hit": path_hit}

        if words:
            for _, chunk in self.kb.search(" ".join(words), limit=12):
                rel = chunk.source
                path = os.path.join(root, rel)
                if not os.path.exists(path):
                    continue
                if rel in found:
                    found[rel]["score"] += 3
                    found[rel]["content"] = True
                    continue
                try:
                    mtime = datetime.fromtimestamp(os.path.getmtime(path), tz=self.now().tzinfo)
                except OSError:
                    continue
                if since and not (since <= mtime <= (until or self.now())):
                    continue
                found[rel] = {"rel": rel, "path": path, "score": 3, "mtime": mtime,
                              "content": True, "path_hit": False}

        for item in found.values():
            item["send"] = self._can_send(item["rel"], item["path"])

        results = sorted(found.values(), key=lambda item: (-item["score"], -item["mtime"].timestamp()))
        return results

    def _date_window(self, query: str):
        low = query.lower().replace("ё", "е")
        now = self.now()
        since = until = None
        if "сегодня" in low:
            since = now.replace(hour=0, minute=0, second=0, microsecond=0)
            until = now
        elif "вчера" in low:
            start = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            since, until = start, start + timedelta(days=1)
        elif "недел" in low:
            since = now - timedelta(days=7)
        elif "месяц" in low:
            since = now - timedelta(days=30)
        cleaned = low
        for word in ("сегодня", "вчера", "неделю", "неделя", "месяц", "за"):
            cleaned = re.sub(rf"\b{word}\b", " ", cleaned)
        return since, until, " ".join(cleaned.split())

    def _can_send(self, rel: str, path: str) -> bool:
        parts = rel.split(os.sep)
        if any(part.startswith(".") for part in parts):
            return False
        if any(part in {"data", "libs", "bin", "__pycache__", ".git", "node_modules", "тест"}
               for part in parts):
            return False
        if "сессии" in rel.lower():
            return False
        if not rel.lower().endswith(self.SEND_EXT):
            return False
        try:
            return os.path.getsize(path) <= 45 * 1024 * 1024
        except OSError:
            return False

def json_summary(parsed: dict) -> str:
    parts = [f"вердикт {parsed.get('verdict')}"]
    if parsed.get("missing"):
        parts.append("не найдено: " + ", ".join(parsed["missing"][:8]))
    return "; ".join(parts)


def main() -> None:
    bot = Bot()
    try:
        bot.run()
    finally:
        bot.scheduler.stop()


if __name__ == "__main__":
    main()
