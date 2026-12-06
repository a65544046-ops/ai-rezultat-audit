"""Фоновый планировщик: напоминания, дедлайны, ежедневная и недельная сводки."""
from __future__ import annotations

import threading
import time
import traceback
from datetime import datetime, timedelta

from config import Config, local_now
from store import Store
from tg import TelegramError
from texts import cut, esc

WEEKDAYS = ["ПН", "ВТ", "СР", "ЧТ", "ПТ", "СБ", "ВС"]


class Scheduler(threading.Thread):
    def __init__(self, tg, store: Store, config: Config, digest_builder, kb_refresher=None,
                 mail_digest=None, sales_digest=None, payroll_digest=None,
                 checklist_digest=None):
        super().__init__(daemon=True, name="scheduler")
        self.tg = tg
        self.store = store
        self.config = config
        self.digest_builder = digest_builder
        self.kb_refresher = kb_refresher
        self.mail_digest = mail_digest
        self.sales_digest = sales_digest
        self.payroll_digest = payroll_digest
        self.checklist_digest = checklist_digest
        self._stop = threading.Event()
        self._last_minute = ""

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                traceback.print_exc()
            self._stop.wait(15)

    # ---------- один проход ----------

    def tick(self) -> None:
        now = local_now(self.config.tz_name)
        self._reminders(now)
        self._due_soon(now)
        self._digests(now)
        self._kb_refresh(now)
        self._mail(now)
        self._sales(now)
        self._payroll(now)
        self._checklist(now)

    def _kb_refresh(self, now: datetime) -> None:
        if not self.config.kb_refresh or not self.kb_refresher:
            return
        weekday, hour, minute = self.config.kb_refresh
        if (now.weekday(), now.hour, now.minute) < (weekday, hour, minute):
            return
        iso = now.isocalendar()
        week = f"{iso[0]}-{iso[1]}"
        if self.store.get_kv("kb_refresh") == week:
            return
        try:
            self.kb_refresher()
        except Exception as exc:  # noqa: BLE001
            print(f"[scheduler] обновление базы знаний: {exc}")
        finally:
            self.store.set_kv("kb_refresh", week)

    def _mail(self, now: datetime) -> None:
        if not self.config.mail_check_at or not self.mail_digest:
            return
        hour, minute = self.config.mail_check_at
        if (now.hour, now.minute) < (hour, minute):
            return
        today = now.date().isoformat()
        if self.store.get_kv("mail_digest") == today:
            return
        try:
            self.mail_digest()
        except Exception as exc:  # noqa: BLE001
            print(f"[scheduler] почта: {exc}")
        finally:
            self.store.set_kv("mail_digest", today)

    def _sales(self, now: datetime) -> None:
        if not self.config.sales_check or not self.sales_digest:
            return
        if now.weekday() != 0:
            return
        hour, minute = self.config.sales_check
        if (now.hour, now.minute) < (hour, minute):
            return
        today = now.date().isoformat()
        if self.store.get_kv("sales_digest") == today:
            return
        try:
            self.sales_digest()
        except Exception as exc:  # noqa: BLE001
            print(f"[scheduler] реализация: {exc}")
        finally:
            self.store.set_kv("sales_digest", today)

    def _payroll(self, now: datetime) -> None:
        if not self.config.payroll_check_at or not self.payroll_digest:
            return
        hour, minute = self.config.payroll_check_at
        if (now.hour, now.minute) < (hour, minute):
            return
        today = now.date().isoformat()
        if self.store.get_kv("payroll_check") == today:
            return
        try:
            self.payroll_digest()
        except Exception as exc:  # noqa: BLE001
            print(f"[scheduler] зарплата: {exc}")
        finally:
            self.store.set_kv("payroll_check", today)

    def _checklist(self, now: datetime) -> None:
        if not self.config.checklist_check or not self.checklist_digest:
            return
        if now.weekday() != 0:
            return
        hour, minute = self.config.checklist_check
        if (now.hour, now.minute) < (hour, minute):
            return
        today = now.date().isoformat()
        if self.store.get_kv("checklist_digest") == today:
            return
        try:
            self.checklist_digest()
        except Exception as exc:  # noqa: BLE001
            print(f"[scheduler] чек-лист: {exc}")
        finally:
            self.store.set_kv("checklist_digest", today)

    def _reminders(self, now: datetime) -> None:
        for row in self.store.due_reminders():
            text = f"⏰ <b>Напоминание</b>\n{esc(cut(row['text'], 900))}"
            if row["created_by"]:
                text += f"\n<i>от {esc(row['created_by'])}</i>"
            try:
                self.tg.send_message(row["chat_id"], text)
            except Exception as exc:
                print(f"[scheduler] напоминание #{row['id']}: {exc}")
                continue
            self.store.mark_reminder_sent(row["id"])

    def _due_soon(self, now: datetime) -> None:
        if self.config.only_invoice_topic:
            return
        for row in self.store.due_soon(60):
            mention = f"@{row['assignee']}, " if row["assignee"] else ""
            text = (f"⏳ {mention}<b>срок через час</b>\n"
                    f"#{row['id']} — {esc(cut(row['text'], 600))}")
            try:
                self.tg.send_message(row["chat_id"], text)
            except Exception as exc:
                print(f"[scheduler] дедлайн #{row['id']}: {exc}")
                continue
            self.store.mark_due_notified(row["id"])

    def _digests(self, now: datetime) -> None:
        minute_key = now.strftime("%Y-%m-%d %H:%M")
        if minute_key == self._last_minute:
            return
        self._last_minute = minute_key

        if not self.config.daily_at and not self.config.weekly_at:
            return
        today = now.date().isoformat()
        daily_h, daily_m = self.config.daily_at or (0, 0)
        weekly_wd, weekly_h, weekly_m = self.config.weekly_at or (0, 0, 0)

        chats = []
        for chat in self.store.chats():
            if chat["kind"] not in ("group", "supergroup"):
                continue
            if self.config.allowed_chat_ids and chat["chat_id"] not in self.config.allowed_chat_ids:
                continue
            chats.append(chat)

        for chat in chats:
            chat_id = chat["chat_id"]
            try:
                if self.config.daily_at and (now.hour, now.minute) >= (daily_h, daily_m):
                    if self.store.get_kv(f"daily:{chat_id}") != today:
                        if self._send_digest(chat_id, self.digest_builder(chat_id, weekly=False)):
                            self.store.set_kv(f"daily:{chat_id}", today)
                if self.config.weekly_at and now.weekday() == weekly_wd and \
                        (now.hour, now.minute) >= (weekly_h, weekly_m):
                    if self.store.get_kv(f"weekly:{chat_id}") != today:
                        if self._send_digest(chat_id, self.digest_builder(chat_id, weekly=True)):
                            self.store.set_kv(f"weekly:{chat_id}", today)
            except Exception as exc:
                print(f"[scheduler] сводка {chat_id}: {exc}")

    def _send_digest(self, chat_id: int, text: str) -> bool:
        if not text:
            return True
        try:
            self.tg.send_message(chat_id, text)
            return True
        except TelegramError as exc:
            print(f"[scheduler] сводка в {chat_id}: {exc}")
            # 400/403 — бот удалён из чата или чат недоступен: не повторять каждые 15 секунд.
            return exc.code in (400, 403)


def describe_schedule(config: Config) -> str:
    parts = []
    if config.daily_at:
        h, m = config.daily_at
        parts.append(f"ежедневно {h:02d}:{m:02d}")
    if config.weekly_at:
        wd, wh, wm = config.weekly_at
        parts.append(f"еженедельно {WEEKDAYS[wd]} {wh:02d}:{wm:02d}")
    return ", ".join(parts) if parts else "сводки отключены"
