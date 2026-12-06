"""Хранилище бота: задачи, напоминания, документы, чаты, служебные ключи.

SQLite из стандартной библиотеки, база — data/bot.db.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    assignee TEXT,
    due_at TEXT,
    created_by TEXT,
    creator_id INTEGER,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    done_at TEXT,
    due_notified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    at TEXT NOT NULL,
    created_by TEXT,
    created_at TEXT NOT NULL,
    sent INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    message_id INTEGER,
    file_id TEXT,
    file_name TEXT,
    saved_path TEXT,
    caption TEXT,
    sender TEXT,
    sender_id INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
    chat_id INTEGER PRIMARY KEY,
    title TEXT,
    kind TEXT,
    seen_at TEXT
);

CREATE TABLE IF NOT EXISTS monitor_channels (
    chat_id INTEGER PRIMARY KEY,
    title TEXT,
    username TEXT,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS monitor_seen (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);
CREATE TABLE IF NOT EXISTS chat_context (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    thread_id INTEGER,
    author TEXT,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    thread_id INTEGER,
    message_id INTEGER,
    supplier TEXT,
    inn TEXT,
    kpp TEXT,
    doc_no TEXT,
    doc_date TEXT,
    amount REAL,
    vat_rate REAL,
    vat_amount REAL,
    subject TEXT,
    project TEXT,
    article TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    payer_ok INTEGER,
    flags TEXT,
    created_by TEXT,
    creator_id INTEGER,
    decided_by TEXT,
    decided_at TEXT,
    reject_reason TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_id INTEGER,
    chat_id INTEGER NOT NULL,
    number TEXT,
    amount REAL,
    project TEXT,
    article TEXT,
    status TEXT NOT NULL DEFAULT 'created',
    created_by TEXT,
    created_at TEXT NOT NULL,
    kontur_ref TEXT
);
CREATE TABLE IF NOT EXISTS refs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(kind, value)
);
CREATE TABLE IF NOT EXISTS topics (
    chat_id INTEGER NOT NULL,
    thread_id INTEGER NOT NULL,
    name TEXT,
    kind TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, thread_id)
);
CREATE TABLE IF NOT EXISTS pending (
    chat_id INTEGER NOT NULL,
    thread_id INTEGER NOT NULL DEFAULT 0,
    invoice_id INTEGER,
    field TEXT,
    user_id INTEGER,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, thread_id)
);
CREATE TABLE IF NOT EXISTS payment_approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    thread_id INTEGER,
    message_id INTEGER,
    number TEXT,
    amount REAL,
    counterparty TEXT,
    purpose TEXT,
    kbk TEXT,
    project TEXT,
    article TEXT,
    items_json TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    comment TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    decided_by TEXT,
    decided_at TEXT
);
CREATE TABLE IF NOT EXISTS payment_pending (
    chat_id INTEGER NOT NULL,
    thread_id INTEGER NOT NULL DEFAULT 0,
    approval_id INTEGER,
    field TEXT,
    user_id INTEGER,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, thread_id)
);
CREATE TABLE IF NOT EXISTS expense_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    thread_id INTEGER,
    number TEXT,
    created_at TEXT NOT NULL,
    counterparty TEXT,
    inn TEXT,
    purpose TEXT,
    amount REAL,
    project TEXT,
    article TEXT,
    kind TEXT NOT NULL DEFAULT 'prepayment',
    due_date TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    invoice_ref TEXT,
    comment TEXT,
    created_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_expense_requests_chat ON expense_requests(chat_id, status);
CREATE TABLE IF NOT EXISTS payment_registers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    thread_id INTEGER,
    number TEXT,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    total REAL,
    requests_json TEXT,
    decided_by TEXT,
    decided_at TEXT,
    message_id INTEGER,
    comment TEXT
);
CREATE INDEX IF NOT EXISTS idx_payment_registers_chat ON payment_registers(chat_id, status);
CREATE TABLE IF NOT EXISTS zrs_pending (
    chat_id INTEGER NOT NULL,
    thread_id INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'request',
    ref_id INTEGER,
    field TEXT,
    user_id INTEGER,
    created_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, thread_id)
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    thread_id INTEGER,
    message_id INTEGER,
    file_name TEXT,
    verdict TEXT,
    summary TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS payroll_paid (
    period TEXT PRIMARY KEY,
    paid_at TEXT NOT NULL,
    paid_by TEXT
);
CREATE TABLE IF NOT EXISTS mail_seen (
    uid TEXT PRIMARY KEY,
    seen_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


class Store:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with self._db() as db:
            db.executescript(SCHEMA)
            for table, columns in {"documents": {"kind": "TEXT", "text": "TEXT",
                                                  "thread_id": "INTEGER"},
                                   "pending": {"user_id": "INTEGER"},
                                   "invoices": {"bank_account": "TEXT", "bank_name": "TEXT",
                                                "bik": "TEXT", "corr_account": "TEXT",
                                                "payment_file": "TEXT"}}.items():
                existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                for name, ctype in columns.items():
                    if name not in existing:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ctype}")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA busy_timeout=15000")
        try:
            yield db
            db.commit()
        finally:
            db.close()

    # ---------- чаты ----------

    def monitor_add(self, chat_id: int, title: str | None, username: str | None) -> None:
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO monitor_channels(chat_id,title,username,added_at) VALUES(?,?,?,?)",
                       (chat_id, title, username, iso(datetime.now().astimezone())))

    def monitor_remove(self, chat_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM monitor_channels WHERE chat_id=?", (chat_id,))

    def monitor_list(self) -> list:
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM monitor_channels ORDER BY title")]

    def monitor_has(self, chat_id: int) -> bool:
        with self._db() as db:
            return db.execute("SELECT 1 FROM monitor_channels WHERE chat_id=?", (chat_id,)).fetchone() is not None

    def monitor_mark(self, chat_id: int, message_id: int) -> bool:
        with self._db() as db:
            cur = db.execute("INSERT OR IGNORE INTO monitor_seen(chat_id,message_id,created_at) VALUES(?,?,?)",
                             (chat_id, message_id, iso(datetime.now().astimezone())))
            return cur.rowcount > 0

    def add_chat_context(self, chat_id: int, thread_id, author: str, text: str) -> None:
        if not (text or "").strip():
            return
        with self._db() as db:
            db.execute("INSERT INTO chat_context(chat_id,thread_id,author,text,created_at) VALUES(?,?,?,?,?)",
                       (chat_id, thread_id, author, text[:2000], iso(datetime.now().astimezone())))
            db.execute("DELETE FROM chat_context WHERE id NOT IN "
                       "(SELECT id FROM chat_context WHERE chat_id=? AND (thread_id IS ? OR thread_id=?) "
                       "ORDER BY id DESC LIMIT 60)", (chat_id, thread_id, thread_id))

    def recent_chat_context(self, chat_id: int, thread_id, limit: int = 12) -> list:
        with self._db() as db:
            rows = db.execute("SELECT author,text,created_at FROM chat_context WHERE chat_id=? "
                              "AND (thread_id IS ? OR thread_id=?) ORDER BY id DESC LIMIT ?",
                              (chat_id, thread_id, thread_id, limit)).fetchall()
            return [dict(r) for r in reversed(rows)]

    def touch_chat(self, chat_id: int, title: str | None, kind: str | None) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO chats(chat_id, title, kind, seen_at) VALUES(?,?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, kind=excluded.kind, "
                "seen_at=excluded.seen_at",
                (chat_id, title, kind, iso(datetime.now().astimezone())),
            )

    def chats(self) -> list[sqlite3.Row]:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM chats WHERE seen_at >= ? ORDER BY seen_at DESC",
                (iso(datetime.now().astimezone() - timedelta(days=60)),),
            ).fetchall()

    # ---------- задачи ----------

    def add_task(self, chat_id: int, text: str, assignee: str | None, due_at: datetime | None,
                 created_by: str | None, creator_id: int | None) -> int:
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO tasks(chat_id, text, assignee, due_at, created_by, creator_id, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (chat_id, text, assignee, iso(due_at) if due_at else None,
                 created_by, creator_id, iso(datetime.now().astimezone())),
            )
            return int(cur.lastrowid)

    def task(self, task_id: int) -> sqlite3.Row | None:
        with self._db() as db:
            return db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()

    def open_tasks(self, chat_id: int, limit: int = 50) -> list[sqlite3.Row]:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM tasks WHERE chat_id=? AND status='open' "
                "ORDER BY (due_at IS NULL), due_at, id LIMIT ?",
                (chat_id, limit),
            ).fetchall()

    def tasks_for_person(self, chat_id: int, username: str, limit: int = 50) -> list[sqlite3.Row]:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM tasks WHERE chat_id=? AND status='open' AND lower(assignee)=lower(?) "
                "ORDER BY (due_at IS NULL), due_at, id LIMIT ?",
                (chat_id, username.lstrip("@"), limit),
            ).fetchall()

    def complete_task(self, task_id: int) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE tasks SET status='done', done_at=? WHERE id=?",
                (iso(datetime.now().astimezone()), task_id),
            )

    def delete_task(self, task_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM tasks WHERE id=?", (task_id,))

    def snooze_task(self, task_id: int, days: int = 1) -> datetime | None:
        row = self.task(task_id)
        if not row:
            return None
        now = datetime.now().astimezone()
        base = parse_iso(row["due_at"]) if row["due_at"] else now
        if base < now:
            base = now
        new_due = base + timedelta(days=days)
        with self._db() as db:
            db.execute("UPDATE tasks SET due_at=?, due_notified=0 WHERE id=?",
                       (iso(new_due), task_id))
        return new_due

    def due_soon(self, window_minutes: int = 60) -> list[sqlite3.Row]:
        now = datetime.now().astimezone()
        border = now + timedelta(minutes=window_minutes)
        with self._db() as db:
            rows = db.execute(
                "SELECT * FROM tasks WHERE status='open' AND due_at IS NOT NULL AND due_notified=0"
            ).fetchall()
        result = []
        for row in rows:
            due = parse_iso(row["due_at"])
            if now <= due <= border:
                result.append(row)
        return result

    def mark_due_notified(self, task_id: int) -> None:
        with self._db() as db:
            db.execute("UPDATE tasks SET due_notified=1 WHERE id=?", (task_id,))

    def completed_since(self, chat_id: int, since: datetime) -> list[sqlite3.Row]:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM tasks WHERE chat_id=? AND status='done' AND done_at>=? "
                "ORDER BY done_at DESC",
                (chat_id, iso(since)),
            ).fetchall()

    def stats(self, chat_id: int) -> dict:
        now = datetime.now().astimezone()
        today_end = now.replace(hour=23, minute=59, second=59, microsecond=0)
        rows = self.open_tasks(chat_id, limit=500)
        overdue = today = no_due = 0
        for row in rows:
            if not row["due_at"]:
                no_due += 1
                continue
            due = parse_iso(row["due_at"])
            if due < now:
                overdue += 1
            elif due <= today_end:
                today += 1
        return {"open": len(rows), "overdue": overdue, "today": today, "no_due": no_due}

    # ---------- напоминания ----------

    def add_reminder(self, chat_id: int, text: str, at: datetime, created_by: str | None) -> int:
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO reminders(chat_id, text, at, created_by, created_at) VALUES(?,?,?,?,?)",
                (chat_id, text, iso(at), created_by, iso(datetime.now().astimezone())),
            )
            return int(cur.lastrowid)

    def due_reminders(self) -> list[sqlite3.Row]:
        now = iso(datetime.now().astimezone())
        with self._db() as db:
            return db.execute(
                "SELECT * FROM reminders WHERE sent=0 AND at<=? ORDER BY at", (now,)
            ).fetchall()

    def mark_reminder_sent(self, reminder_id: int) -> None:
        with self._db() as db:
            db.execute("UPDATE reminders SET sent=1 WHERE id=?", (reminder_id,))

    def reminders(self, chat_id: int, limit: int = 20) -> list[sqlite3.Row]:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM reminders WHERE chat_id=? AND sent=0 ORDER BY at LIMIT ?",
                (chat_id, limit),
            ).fetchall()

    # ---------- документы ----------

    def add_document(self, chat_id: int, message_id: int | None, file_id: str | None,
                     file_name: str | None, saved_path: str | None, caption: str | None,
                     sender: str | None, sender_id: int | None,
                     kind: str | None = None, text: str | None = None,
                     thread_id: int | None = None) -> int:
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO documents(chat_id, message_id, file_id, file_name, saved_path, "
                "caption, sender, sender_id, kind, text, thread_id, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (chat_id, message_id, file_id, file_name, saved_path, caption, sender, sender_id,
                 kind, text, thread_id, iso(datetime.now().astimezone())),
            )
            return int(cur.lastrowid)

    def document(self, document_id: int):
        with self._db() as db:
            return db.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()

    def recent_documents(self, chat_id: int, limit: int = 10) -> list[sqlite3.Row]:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM documents WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()

    def documents_since(self, chat_id: int, since: datetime) -> int:
        with self._db() as db:
            row = db.execute(
                "SELECT COUNT(*) AS n FROM documents WHERE chat_id=? AND created_at>=?",
                (chat_id, iso(since)),
            ).fetchone()
        return int(row["n"])


    # ---------- счета и управленческий учёт ----------

    INVOICE_FIELDS = {"supplier", "inn", "kpp", "doc_no", "doc_date", "amount", "vat_rate",
                      "vat_amount", "subject", "project", "article", "status", "payer_ok",
                      "flags", "decided_by", "decided_at", "reject_reason", "message_id",
                      "bank_account", "bank_name", "bik", "corr_account"}

    def supplier_lookup(self, inn: str | None = None, bik: str | None = None):
        """Найти ранее сохранённого поставщика по ИНН и/или БИК (юрлицо, банк, счёт)."""
        inn = (inn or "").strip()
        bik = (bik or "").strip()
        if not inn and not bik:
            return None
        query = ("SELECT supplier, inn, kpp, bank_name, bik, bank_account, corr_account "
                 "FROM invoices WHERE status IN ('pending','approved','paid') AND supplier IS NOT NULL ")
        args: list = []
        if inn:
            query += "AND inn=? "
            args.append(inn)
        if bik:
            query += "AND (bik=? OR corr_account IS NOT NULL) " if False else "AND bik=? "
            args.append(bik)
        query += "AND TRIM(supplier) NOT IN ('', 'уточнить') ORDER BY id DESC LIMIT 1"
        with self._db() as db:
            row = db.execute(query, args).fetchone()
        return row

    def create_invoice(self, chat_id: int, thread_id: int | None, message_id: int | None,
                       data: dict, created_by: str | None, creator_id: int | None) -> int:
        now = iso(datetime.now().astimezone())
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO invoices(chat_id, thread_id, message_id, supplier, inn, kpp, doc_no, "
                "doc_date, amount, vat_rate, vat_amount, subject, project, article, status, payer_ok, "
                "flags, created_by, creator_id, created_at, bank_account, bank_name, bik, corr_account) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (chat_id, thread_id, message_id, data.get("supplier"), data.get("inn"),
                 data.get("kpp"), data.get("doc_no"), data.get("doc_date"), data.get("amount"),
                 data.get("vat_rate"), data.get("vat_amount"),
                 data.get("purpose") or data.get("subject"),
                 data.get("project") or "", data.get("article") or "",
                 "pending", 1 if data.get("payer_ok") else 0, ",".join(data.get("flags") or []),
                 created_by, creator_id, now, data.get("bank_account"), data.get("bank_name"),
                 data.get("bik"), data.get("corr_account")),
            )
            return int(cur.lastrowid)

    def invoice(self, invoice_id: int):
        with self._db() as db:
            return db.execute("SELECT * FROM invoices WHERE id=?", (invoice_id,)).fetchone()

    def latest_pending_invoice(self, chat_id: int, thread_id: int | None):
        with self._db() as db:
            return db.execute(
                "SELECT * FROM invoices WHERE chat_id=? AND coalesce(thread_id,0)=coalesce(?,0) "
                "AND status='pending' ORDER BY id DESC LIMIT 1",
                (chat_id, thread_id),
            ).fetchone()

    def update_invoice(self, invoice_id: int, **fields) -> None:
        fields = {key: value for key, value in fields.items() if key in self.INVOICE_FIELDS}
        if not fields:
            return
        assignments = ", ".join(f"{key}=?" for key in fields)
        with self._db() as db:
            db.execute(f"UPDATE invoices SET {assignments} WHERE id=?", (*fields.values(), invoice_id))

    def decide_invoice(self, invoice_id: int, status: str, decided_by: str,
                       reason: str | None = None) -> None:
        self.update_invoice(invoice_id, status=status, decided_by=decided_by,
                            decided_at=iso(datetime.now().astimezone()), reject_reason=reason)

    def invoices(self, chat_id: int, limit: int = 20) -> list:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM invoices WHERE chat_id=? ORDER BY id DESC LIMIT ?", (chat_id, limit)
            ).fetchall()

    def all_invoices(self) -> list:
        with self._db() as db:
            return db.execute("SELECT * FROM invoices ORDER BY id").fetchall()

    def find_duplicate(self, chat_id: int, inn: str | None, doc_no: str | None,
                       amount: float | None) -> object | None:
        if not (inn and doc_no):
            return None
        with self._db() as db:
            return db.execute(
                "SELECT * FROM invoices WHERE chat_id=? AND inn=? AND doc_no=? AND "
                "abs(coalesce(amount,0) - coalesce(?,0)) < 0.01",
                (chat_id, inn, doc_no, amount),
            ).fetchone()

    # ---------- заявки на оплату ----------

    def create_payment(self, invoice_id: int, chat_id: int, amount: float | None,
                       project: str, article: str, created_by: str) -> int:
        now = datetime.now().astimezone()
        with self._db() as db:
            year = now.year
            row = db.execute(
                "SELECT COUNT(*) AS n FROM payments WHERE number LIKE ?", (f"ЗП-{year}-%",)
            ).fetchone()
            number = f"ЗП-{year}-{int(row['n']) + 1:04d}"
            cur = db.execute(
                "INSERT INTO payments(invoice_id, chat_id, number, amount, project, article, "
                "status, created_by, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (invoice_id, chat_id, number, amount, project, article, "created",
                 created_by, iso(now)),
            )
            return int(cur.lastrowid)

    def payment(self, payment_id: int):
        with self._db() as db:
            return db.execute("SELECT * FROM payments WHERE id=?", (payment_id,)).fetchone()

    def open_invoices(self, chat_id: int) -> list:
        with self._db() as db:
            rows = db.execute("SELECT id FROM invoices WHERE chat_id=? AND status IN ('pending','approved') ORDER BY id DESC", (chat_id,)).fetchall()
        return [self.invoice(row["id"]) for row in rows]

    def invoice_by_message(self, chat_id: int, message_id: int):
        with self._db() as db:
            row = db.execute("SELECT id FROM invoices WHERE chat_id=? AND message_id=? ORDER BY id DESC LIMIT 1", (chat_id, message_id)).fetchone()
        return self.invoice(row["id"]) if row else None

    def mark_invoice_paid(self, invoice_id: int, path: str) -> None:
        with self._db() as db:
            db.execute("UPDATE invoices SET status='paid', payment_file=? WHERE id=?", (path, invoice_id))

    def payments(self, chat_id: int, limit: int = 20) -> list:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM payments WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()

    def payment_by_invoice(self, invoice_id: int):
        with self._db() as db:
            return db.execute(
                "SELECT * FROM payments WHERE invoice_id=? ORDER BY id DESC LIMIT 1",
                (invoice_id,),
            ).fetchone()

    # ---------- справочники ----------

    def add_ref(self, kind: str, value: str) -> None:
        value = value.strip()
        if not value:
            return
        with self._db() as db:
            db.execute(
                "INSERT OR IGNORE INTO refs(kind, value, created_at) VALUES(?,?,?)",
                (kind, value, iso(datetime.now().astimezone())),
            )

    def refs(self, kind: str, limit: int = 30) -> list[str]:
        with self._db() as db:
            rows = db.execute(
                "SELECT value FROM refs WHERE kind=? ORDER BY id LIMIT ?", (kind, limit)
            ).fetchall()
        return [row["value"] for row in rows]

    # ---------- темы форума ----------

    def topic(self, chat_id: int, thread_id: int):
        with self._db() as db:
            return db.execute(
                "SELECT * FROM topics WHERE chat_id=? AND thread_id=?", (chat_id, thread_id)
            ).fetchone()

    def set_topic(self, chat_id: int, thread_id: int, name: str | None, kind: str | None) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO topics(chat_id, thread_id, name, kind, created_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(chat_id, thread_id) DO UPDATE SET name=excluded.name, kind=excluded.kind",
                (chat_id, thread_id, name, kind, iso(datetime.now().astimezone())),
            )

    # ---------- ожидание ответа (причина отказа, проект, статья) ----------

    def set_pending(self, chat_id: int, thread_id: int, invoice_id: int, field: str,
                    user_id: int | None = None) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO pending(chat_id, thread_id, invoice_id, field, user_id, created_at) "
                "VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(chat_id, thread_id) DO UPDATE SET invoice_id=excluded.invoice_id, "
                "field=excluded.field, user_id=excluded.user_id, created_at=excluded.created_at",
                (chat_id, thread_id or 0, invoice_id, field, user_id,
                 iso(datetime.now().astimezone())),
            )

    def pending(self, chat_id: int, thread_id: int):
        with self._db() as db:
            return db.execute(
                "SELECT * FROM pending WHERE chat_id=? AND thread_id=?", (chat_id, thread_id or 0)
            ).fetchone()

    def clear_pending(self, chat_id: int, thread_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM pending WHERE chat_id=? AND thread_id=?",
                       (chat_id, thread_id or 0))

    # ---------- платежи на согласование ----------

    def create_payment_approval(self, chat_id: int, thread_id: int | None, amount: float,
                                counterparty: str, purpose: str, kbk: str, project: str,
                                article: str, items: list[dict], created_by: str) -> int:
        now = datetime.now().astimezone()
        with self._db() as db:
            year = now.year
            row = db.execute(
                "SELECT COUNT(*) AS n FROM payment_approvals WHERE number LIKE ?",
                (f"ПЛ-{year}-%",),
            ).fetchone()
            number = f"ПЛ-{year}-{int(row['n']) + 1:04d}"
            cur = db.execute(
                "INSERT INTO payment_approvals(chat_id, thread_id, number, amount, counterparty, "
                "purpose, kbk, project, article, items_json, status, created_by, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (chat_id, thread_id, number, amount, counterparty, purpose, kbk, project,
                 article, json.dumps(items, ensure_ascii=False), "pending", created_by,
                 iso(now)),
            )
            return int(cur.lastrowid)

    def find_pending_payment_approval(self, chat_id: int, thread_id: int | None,
                                      amount: float, counterparty: str):
        with self._db() as db:
            return db.execute(
                "SELECT * FROM payment_approvals WHERE chat_id=? AND thread_id IS ? AND "
                "status='pending' AND ABS(amount-?)<0.01 AND counterparty=? "
                "ORDER BY id DESC LIMIT 1",
                (chat_id, thread_id, amount, counterparty),
            ).fetchone()

    def payment_approval(self, approval_id: int):
        with self._db() as db:
            return db.execute("SELECT * FROM payment_approvals WHERE id=?", (approval_id,)).fetchone()

    def set_payment_message(self, approval_id: int, message_id: int) -> None:
        with self._db() as db:
            db.execute("UPDATE payment_approvals SET message_id=? WHERE id=?",
                       (message_id, approval_id))

    def decide_payment_approval(self, approval_id: int, status: str, by: str,
                                comment: str | None = None) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE payment_approvals SET status=?, decided_by=?, decided_at=?, comment=COALESCE(?, comment) "
                "WHERE id=?",
                (status, by, iso(datetime.now().astimezone()), comment, approval_id),
            )

    def update_payment_approval(self, approval_id: int, *, project: str | None = None,
                                article: str | None = None) -> None:
        fields, values = [], []
        if project is not None:
            fields.append("project=?")
            values.append(project)
        if article is not None:
            fields.append("article=?")
            values.append(article)
        if not fields:
            return
        values.append(approval_id)
        with self._db() as db:
            db.execute(f"UPDATE payment_approvals SET {', '.join(fields)} WHERE id=?", values)

    def set_payment_comment(self, approval_id: int, comment: str, by: str) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE payment_approvals SET comment=?, decided_by=? WHERE id=?",
                (comment, by, approval_id),
            )

    def set_payment_pending(self, chat_id: int, thread_id: int, approval_id: int, field: str,
                            user_id: int | None = None) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO payment_pending(chat_id, thread_id, approval_id, field, user_id, created_at) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(chat_id, thread_id) DO UPDATE SET "
                "approval_id=excluded.approval_id, field=excluded.field, user_id=excluded.user_id, "
                "created_at=excluded.created_at",
                (chat_id, thread_id or 0, approval_id, field, user_id,
                 iso(datetime.now().astimezone())),
            )

    def payment_pending(self, chat_id: int, thread_id: int):
        with self._db() as db:
            return db.execute(
                "SELECT * FROM payment_pending WHERE chat_id=? AND thread_id=?",
                (chat_id, thread_id or 0),
            ).fetchone()

    def clear_payment_pending(self, chat_id: int, thread_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM payment_pending WHERE chat_id=? AND thread_id=?",
                       (chat_id, thread_id or 0))

    # ---------- заявки на расход средств (ЗРС) ----------

    @staticmethod
    def _next_number(db, table: str, prefix: str) -> str:
        """Следующий номер вида ПРЕФИКС-2026-0001 по максимальному существующему."""
        rows = db.execute(f"SELECT number FROM {table} WHERE number LIKE ?",
                          (f"{prefix}-%",)).fetchall()
        top = 0
        for row in rows:
            tail = str(row["number"] or "").rsplit("-", 1)[-1]
            if tail.isdigit():
                top = max(top, int(tail))
        return f"{prefix}-{top + 1:04d}"

    def add_expense_request(self, chat_id: int, thread_id: int | None, counterparty: str,
                            amount: float, purpose: str | None = None,
                            project: str | None = None, article: str | None = None,
                            kind: str = "prepayment", due_date: str | None = None,
                            inn: str | None = None, invoice_ref: str | None = None,
                            comment: str | None = None, created_by: str | None = None) -> int:
        now = datetime.now().astimezone()
        with self._db() as db:
            number = self._next_number(db, "expense_requests", f"ЗРС-{now.year}")
            cur = db.execute(
                "INSERT INTO expense_requests(chat_id, thread_id, number, created_at, "
                "counterparty, inn, purpose, amount, project, article, kind, due_date, status, "
                "invoice_ref, comment, created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (chat_id, thread_id, number, iso(now), counterparty, inn, purpose,
                 float(amount or 0), project or "уточнить", article or "уточнить", kind,
                 due_date, "new", invoice_ref, comment, created_by),
            )
            return int(cur.lastrowid)

    def expense_requests(self, chat_id: int, limit: int = 200) -> list:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM expense_requests WHERE chat_id=? ORDER BY id LIMIT ?",
                (chat_id, limit),
            ).fetchall()

    def expense_request(self, request_id: int):
        with self._db() as db:
            return db.execute("SELECT * FROM expense_requests WHERE id=?",
                              (request_id,)).fetchone()

    def set_request_status(self, request_id: int, status: str,
                           comment: str | None = None) -> None:
        with self._db() as db:
            db.execute(
                "UPDATE expense_requests SET status=?, comment=COALESCE(?, comment) WHERE id=?",
                (status, comment, request_id),
            )

    def toggle_request(self, request_id: int) -> str | None:
        """Галочка «в реестр»: new ↔ selected. None — заявку менять уже нельзя."""
        with self._db() as db:
            row = db.execute("SELECT status FROM expense_requests WHERE id=?",
                             (request_id,)).fetchone()
            if not row or row["status"] not in ("new", "selected"):
                return None
            status = "new" if row["status"] == "selected" else "selected"
            db.execute("UPDATE expense_requests SET status=? WHERE id=?", (status, request_id))
            return status

    def select_requests(self, chat_id: int, selected: bool,
                        statuses: tuple = ("new", "selected")) -> int:
        marks = ",".join("?" for _ in statuses)
        with self._db() as db:
            cur = db.execute(
                f"UPDATE expense_requests SET status=? WHERE chat_id=? AND status IN ({marks})",
                ("selected" if selected else "new", chat_id, *statuses),
            )
            return int(cur.rowcount)

    def selected_requests(self, chat_id: int) -> list:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM expense_requests WHERE chat_id=? AND status='selected' ORDER BY id",
                (chat_id,),
            ).fetchall()

    def create_payment_register(self, chat_id: int, thread_id: int | None,
                                request_ids: list[int], created_by: str | None = None) -> int:
        ids = [int(value) for value in request_ids]
        if not ids:
            raise ValueError("нет отмеченных заявок")
        marks = ",".join("?" for _ in ids)
        now = datetime.now().astimezone()
        with self._db() as db:
            rows = db.execute(
                f"SELECT * FROM expense_requests WHERE chat_id=? AND id IN ({marks}) ORDER BY id",
                (chat_id, *ids),
            ).fetchall()
            if not rows:
                raise ValueError("заявки не найдены")
            items, total = [], 0.0
            for row in rows:
                amount = float(row["amount"] or 0)
                total += amount
                items.append({
                    "id": row["id"], "number": row["number"],
                    "counterparty": row["counterparty"], "inn": row["inn"],
                    "purpose": row["purpose"], "amount": round(amount, 2),
                    "project": row["project"], "article": row["article"],
                    "kind": row["kind"], "due_date": row["due_date"],
                })
            number = self._next_number(db, "payment_registers", f"РП-{now.year}")
            cur = db.execute(
                "INSERT INTO payment_registers(chat_id, thread_id, number, created_at, status, "
                "total, requests_json, decided_by, decided_at, message_id, comment) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (chat_id, thread_id, number, iso(now), "pending", round(total, 2),
                 json.dumps(items, ensure_ascii=False), None, None, None, None),
            )
            register_id = int(cur.lastrowid)
            marks_items = ",".join("?" for _ in items)
            db.execute(
                f"UPDATE expense_requests SET status='in_register' WHERE id IN ({marks_items})",
                tuple(item["id"] for item in items),
            )
            return register_id

    def payment_register(self, register_id: int):
        with self._db() as db:
            return db.execute("SELECT * FROM payment_registers WHERE id=?",
                              (register_id,)).fetchone()

    def set_register_message(self, register_id: int, message_id: int) -> None:
        with self._db() as db:
            db.execute("UPDATE payment_registers SET message_id=? WHERE id=?",
                       (message_id, register_id))

    def decide_register(self, register_id: int, status: str, by: str,
                        comment: str | None = None) -> None:
        """Решение по реестру. approved/paid — заявки «в реестре»/«оплачены»,
        rejected — возвращаются в 'new'."""
        with self._db() as db:
            row = db.execute("SELECT * FROM payment_registers WHERE id=?",
                             (register_id,)).fetchone()
            if not row:
                return
            db.execute(
                "UPDATE payment_registers SET status=?, decided_by=?, decided_at=?, "
                "comment=COALESCE(?, comment) WHERE id=?",
                (status, by, iso(datetime.now().astimezone()), comment, register_id),
            )
            try:
                items = json.loads(row["requests_json"] or "[]")
            except (TypeError, ValueError):
                items = []
            ids = [int(item["id"]) for item in items if item.get("id") is not None]
            if not ids:
                return
            marks = ",".join("?" for _ in ids)
            if status == "approved":
                db.execute(f"UPDATE expense_requests SET status='in_register' "
                           f"WHERE id IN ({marks})", tuple(ids))
            elif status == "rejected":
                db.execute(f"UPDATE expense_requests SET status='new' "
                           f"WHERE id IN ({marks})", tuple(ids))
            elif status == "paid":
                db.execute(f"UPDATE expense_requests SET status='paid' "
                           f"WHERE id IN ({marks})", tuple(ids))

    def registers(self, chat_id: int, limit: int = 20) -> list:
        with self._db() as db:
            return db.execute(
                "SELECT * FROM payment_registers WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()

    def set_zrs_pending(self, chat_id: int, thread_id: int | None, kind: str,
                        ref_id: int | None = None, field: str | None = None,
                        user_id: int | None = None) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO zrs_pending(chat_id, thread_id, kind, ref_id, field, user_id, "
                "created_at) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(chat_id, thread_id) DO UPDATE SET kind=excluded.kind, "
                "ref_id=excluded.ref_id, field=excluded.field, user_id=excluded.user_id, "
                "created_at=excluded.created_at",
                (chat_id, thread_id or 0, kind, ref_id, field, user_id,
                 iso(datetime.now().astimezone())),
            )

    def zrs_pending(self, chat_id: int, thread_id: int):
        with self._db() as db:
            return db.execute(
                "SELECT * FROM zrs_pending WHERE chat_id=? AND thread_id=?",
                (chat_id, thread_id or 0),
            ).fetchone()

    def clear_zrs_pending(self, chat_id: int, thread_id: int) -> None:
        with self._db() as db:
            db.execute("DELETE FROM zrs_pending WHERE chat_id=? AND thread_id=?",
                       (chat_id, thread_id or 0))

    # ---------- проверка договоров ----------

    def add_review(self, chat_id: int, thread_id: int | None, message_id: int | None,
                   file_name: str, verdict: str, summary: str, created_by: str) -> int:
        with self._db() as db:
            cur = db.execute(
                "INSERT INTO reviews(chat_id, thread_id, message_id, file_name, verdict, summary, "
                "created_by, created_at) VALUES(?,?,?,?,?,?,?,?)",
                (chat_id, thread_id, message_id, file_name, verdict, summary, created_by,
                 iso(datetime.now().astimezone())),
            )
            return int(cur.lastrowid)

    # ---------- почта ----------

    def mail_is_seen(self, uid: str) -> bool:
        with self._db() as db:
            return db.execute("SELECT 1 FROM mail_seen WHERE uid=?", (uid,)).fetchone() is not None

    def mark_mail_seen(self, uid: str) -> None:
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO mail_seen(uid, seen_at) VALUES(?,?)",
                       (uid, iso(datetime.now().astimezone())))

    # ---------- зарплата ----------

    def payroll_is_paid(self, period: str) -> bool:
        with self._db() as db:
            return db.execute("SELECT 1 FROM payroll_paid WHERE period=?", (period,)).fetchone() is not None

    def mark_payroll_paid(self, period: str, paid_by: str) -> None:
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO payroll_paid(period, paid_at, paid_by) VALUES(?,?,?)",
                       (period, iso(datetime.now().astimezone()), paid_by))

    # ---------- служебное ----------

    def get_kv(self, key: str) -> str | None:
        with self._db() as db:
            row = db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_kv(self, key: str, value: str) -> None:
        with self._db() as db:
            db.execute(
                "INSERT INTO kv(key, value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
