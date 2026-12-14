"""SQLite-хранилище: пользователи, сессии, аудит, чат."""

from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from . import config
from .security import hash_password, validate_password


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(config.DB_PATH), timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _migrate_users_rate(conn: sqlite3.Connection) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "hourly_rate" not in cols:
        conn.execute("ALTER TABLE users ADD COLUMN hourly_rate REAL NOT NULL DEFAULT 0")


def _migrate_payment_requests(conn: sqlite3.Connection) -> None:
    """Мягкие миграции для уже существующих баз: ALTER TABLE с проверкой колонки."""
    columns = _table_columns(conn, "payment_requests")
    if "selected" not in columns:
        conn.execute("ALTER TABLE payment_requests ADD COLUMN selected INTEGER NOT NULL DEFAULT 0")
    if "register_id" not in columns:
        conn.execute("ALTER TABLE payment_requests ADD COLUMN register_id INTEGER")
    # Очередь на реальную оплату (исполнитель — агент с доступом к банку).
    if "pay_status" not in columns:
        conn.execute("ALTER TABLE payment_requests ADD COLUMN pay_status TEXT NOT NULL DEFAULT 'none'")
    if "pay_requested_at" not in columns:
        conn.execute("ALTER TABLE payment_requests ADD COLUMN pay_requested_at TEXT")
    if "pay_requested_by" not in columns:
        conn.execute("ALTER TABLE payment_requests ADD COLUMN pay_requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL")
    if "pay_error" not in columns:
        conn.execute("ALTER TABLE payment_requests ADD COLUMN pay_error TEXT")
    for column in ("bank_bic", "bank_account", "bank_name"):
        if column not in _table_columns(conn, "payment_requests"):
            conn.execute("ALTER TABLE payment_requests ADD COLUMN %s TEXT" % column)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payment_counterparty ON payment_requests(counterparty, inn)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payment_selected ON payment_requests(selected)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payment_register ON payment_requests(register_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_payment_pay_status ON payment_requests(pay_status)")


def init_db() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        config.DB_PATH.parent.chmod(0o700)
    except OSError:
        pass
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'viewer',
                password_hash TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                must_change INTEGER NOT NULL DEFAULT 0,
                hourly_rate REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at REAL NOT NULL,
                created_at TEXT NOT NULL,
                ip TEXT,
                user_agent TEXT
            );
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                action TEXT NOT NULL,
                meta TEXT,
                ip TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chat_threads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id INTEGER NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                meta TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS invites (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL,
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                created_at TEXT NOT NULL,
                expires_at REAL NOT NULL,
                used_at TEXT,
                used_by INTEGER REFERENCES users(id) ON DELETE SET NULL
            );
            CREATE TABLE IF NOT EXISTS ai_corrections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                process TEXT NOT NULL,
                object_ref TEXT,
                field TEXT NOT NULL,
                before_value TEXT,
                after_value TEXT,
                user_id INTEGER,
                user_name TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_ai_corr_process ON ai_corrections(process, created_at);
            CREATE TABLE IF NOT EXISTS payment_registers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                number TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                total REAL NOT NULL DEFAULT 0,
                requests_json TEXT NOT NULL DEFAULT '[]',
                decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                decided_at TEXT,
                comment TEXT
            );
            CREATE TABLE IF NOT EXISTS payment_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                request_date TEXT NOT NULL,
                due_date TEXT,
                counterparty TEXT NOT NULL,
                inn TEXT,
                amount REAL NOT NULL,
                purpose TEXT,
                project TEXT,
                expense_article TEXT,
                invoice_number TEXT,
                invoice_url TEXT,
                initiator TEXT,
                priority TEXT NOT NULL DEFAULT 'normal',
                status TEXT NOT NULL DEFAULT 'pending',
                paid_at TEXT,
                paid_amount REAL,
                paid_bank_doc_id TEXT,
                bank_number TEXT,
                selected INTEGER NOT NULL DEFAULT 0,
                register_id INTEGER REFERENCES payment_registers(id) ON DELETE SET NULL,
                pay_status TEXT NOT NULL DEFAULT 'none',
                pay_requested_at TEXT,
                pay_requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                pay_error TEXT,
                note TEXT,
                bank_bic TEXT,
                bank_account TEXT,
                bank_name TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
            CREATE INDEX IF NOT EXISTS idx_chat_threads_user ON chat_threads(user_id);
            CREATE INDEX IF NOT EXISTS idx_chat_messages_thread ON chat_messages(thread_id);
            CREATE INDEX IF NOT EXISTS idx_invites_email ON invites(email, used_at);
            CREATE INDEX IF NOT EXISTS idx_payment_status ON payment_requests(status, due_date);
            CREATE INDEX IF NOT EXISTS idx_payment_bank ON payment_requests(paid_bank_doc_id);
            CREATE INDEX IF NOT EXISTS idx_registers_status ON payment_registers(status, created_at);
            """
        )
        _migrate_users_rate(conn)
        _migrate_payment_requests(conn)
        row = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()
        if row and row["n"] == 0:
            email = config.ADMIN_EMAIL.strip().lower()
            if config.PRODUCTION and (not config.ADMIN_PASSWORD or config.ADMIN_PASSWORD.startswith("CHANGE_ME")):
                raise RuntimeError(
                    "Production: задайте сильный ADMIN_PASSWORD (не CHANGE_ME) перед первым запуском"
                )
            password = config.ADMIN_PASSWORD or secrets.token_urlsafe(12)
            must_change = 0 if config.ADMIN_PASSWORD else 1
            conn.execute(
                "INSERT INTO users(email,name,role,password_hash,is_active,must_change,created_at) VALUES(?,?,?,?,1,?,?)",
                (email, config.ADMIN_NAME, "owner", hash_password(password), must_change, utc_now()),
            )
            if not config.ADMIN_PASSWORD:
                path = config.APP_DIR / ".admin-password"
                path.write_text(f"{email}\n{password}\n", encoding="utf-8")
                try:
                    path.chmod(0o600)
                except OSError:
                    pass
            conn.execute(
                "INSERT INTO audit(user_id,action,meta,ip,created_at) VALUES(NULL,?,?,?,?)",
                ("seed_admin", json.dumps({"email": email}, ensure_ascii=False), "local", utc_now()),
            )
            print(f"Создан администратор: {email}")
            if not config.ADMIN_PASSWORD:
                print(f"Пароль записан в {path} (права 600). Смените его после входа.")
    for suffix in ("", "-wal", "-shm"):
        try:
            path = Path(str(config.DB_PATH) + suffix)
            if path.exists():
                path.chmod(0o600)
        except OSError:
            pass


def row_to_dict(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    return dict(row) if row else None


def get_user_by_email(email: str) -> Optional[dict[str, Any]]:
    with db() as conn:
        return row_to_dict(conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone())


def get_user(user_id: int) -> Optional[dict[str, Any]]:
    with db() as conn:
        return row_to_dict(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())


def list_users() -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute(
            "SELECT id,email,name,role,is_active,must_change,hourly_rate,created_at FROM users ORDER BY id"
        ).fetchall()
        return [dict(r) for r in rows]


def create_user(email: str, name: str, role: str, password: str, hourly_rate: float = 0.0) -> dict[str, Any]:
    error = validate_password(password)
    if error:
        raise ValueError(error)
    email = email.strip().lower()
    if "@" in email:
        if len(email) > 160 or email.startswith("@") or email.endswith("@"):
            raise ValueError("Некорректный email")
    else:
        import re as _re
        if not _re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,39}", email):
            raise ValueError("Логин: 3–40 символов, латиница, цифры, точка, дефис или подчёркивание")
    if role not in {"owner", "accountant", "driver", "viewer", "logist"}:
        raise ValueError("Неизвестная роль")
    with db() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO users(email,name,role,password_hash,is_active,must_change,hourly_rate,created_at) VALUES(?,?,?,?,1,1,?,?)",
                (email, name.strip()[:120], role, hash_password(password), round(float(hourly_rate or 0), 2), utc_now()),
            )
        except sqlite3.IntegrityError:
            raise ValueError("Пользователь с таким email уже существует")
        user_id = cur.lastrowid
        conn.execute(
            "INSERT INTO audit(user_id,action,meta,ip,created_at) VALUES(?,?,?,?,?)",
            (user_id, "user_create", json.dumps({"email": email, "role": role}, ensure_ascii=False), "app", utc_now()),
        )
        return row_to_dict(conn.execute("SELECT id,email,name,role,is_active,must_change,created_at FROM users WHERE id=?", (user_id,)).fetchone())  # type: ignore[return-value]


def update_user(user_id: int, *, name: Optional[str] = None, role: Optional[str] = None, is_active: Optional[bool] = None, hourly_rate: Optional[float] = None) -> Optional[dict[str, Any]]:
    fields, values = [], []
    if name is not None:
        fields.append("name = ?")
        values.append(name.strip()[:120])
    if role is not None:
        if role not in {"owner", "accountant", "driver", "viewer", "logist"}:
            raise ValueError("Неизвестная роль")
        fields.append("role = ?")
        values.append(role)
    if is_active is not None:
        fields.append("is_active = ?")
        values.append(1 if is_active else 0)
    if hourly_rate is not None:
        fields.append("hourly_rate = ?")
        values.append(round(float(hourly_rate), 2))
    if not fields:
        with db() as conn:
            return row_to_dict(conn.execute(
                "SELECT id,email,name,role,is_active,must_change,created_at FROM users WHERE id=?",
                (user_id,),
            ).fetchone())
    values.append(user_id)
    with db() as conn:
        conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE id = ?", values)
        return row_to_dict(conn.execute("SELECT id,email,name,role,is_active,must_change,created_at FROM users WHERE id=?", (user_id,)).fetchone())


def count_active_owners(exclude_id: Optional[int] = None) -> int:
    with db() as conn:
        if exclude_id is None:
            return int(conn.execute("SELECT COUNT(*) FROM users WHERE role='owner' AND is_active=1").fetchone()[0])
        return int(conn.execute(
            "SELECT COUNT(*) FROM users WHERE role='owner' AND is_active=1 AND id<>?",
            (exclude_id,),
        ).fetchone()[0])


def set_password(user_id: int, password: str, *, must_change: bool = False) -> None:
    error = validate_password(password)
    if error:
        raise ValueError(error)
    with db() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change = ? WHERE id = ?",
            (hash_password(password), 1 if must_change else 0, user_id),
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def create_session(user_id: int, token_hash: str, hours: int, ip: str, user_agent: str) -> None:
    import time

    with db() as conn:
        conn.execute(
            "INSERT INTO sessions(token_hash,user_id,expires_at,created_at,ip,user_agent) VALUES(?,?,?,?,?,?)",
            (token_hash, user_id, time.time() + hours * 3600, utc_now(), ip[:120], user_agent[:300]),
        )


def get_session(token_hash: str) -> Optional[dict[str, Any]]:
    import time

    with db() as conn:
        row = conn.execute(
            """
            SELECT u.id,u.email,u.name,u.role,u.is_active,u.must_change,COALESCE(u.hourly_rate,0) AS hourly_rate,s.expires_at
            FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ? AND u.is_active = 1
            """,
            (token_hash, time.time()),
        ).fetchone()
        return row_to_dict(row)


def delete_session(token_hash: str) -> None:
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))


def delete_user_sessions(user_id: int) -> None:
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def cleanup_sessions() -> None:
    import time

    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at <= ?", (time.time(),))


def audit(user_id: Optional[int], action: str, meta: Any = None, ip: str = "") -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO audit(user_id,action,meta,ip,created_at) VALUES(?,?,?,?,?)",
            (user_id, action, json.dumps(meta, ensure_ascii=False) if meta is not None else None, ip[:120], utc_now()),
        )


def list_audit(limit: int = 100) -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute(
            "SELECT a.id,a.action,a.meta,a.ip,a.created_at,u.email FROM audit a LEFT JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT ?",
            (max(1, min(limit, 500)),),
        ).fetchall()
        return [dict(r) for r in rows]


def create_thread(user_id: int, title: str) -> dict[str, Any]:
    now = utc_now()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO chat_threads(user_id,title,created_at,updated_at) VALUES(?,?,?,?)",
            (user_id, title.strip()[:120] or "Новый диалог", now, now),
        )
        thread_id = cur.lastrowid
        return dict(conn.execute("SELECT * FROM chat_threads WHERE id=?", (thread_id,)).fetchone())


def list_threads(user_id: int) -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM chat_threads WHERE user_id=? ORDER BY updated_at DESC LIMIT 50", (user_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def get_thread(user_id: int, thread_id: int) -> Optional[dict[str, Any]]:
    with db() as conn:
        return row_to_dict(
            conn.execute("SELECT * FROM chat_threads WHERE id=? AND user_id=?", (thread_id, user_id)).fetchone()
        )


def delete_thread(user_id: int, thread_id: int) -> bool:
    with db() as conn:
        cur = conn.execute("DELETE FROM chat_threads WHERE id=? AND user_id=?", (thread_id, user_id))
        return cur.rowcount > 0


def list_messages(thread_id: int, limit: int = 200) -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute(
            "SELECT id,role,content,meta,created_at FROM chat_messages WHERE thread_id=? ORDER BY id ASC LIMIT ?",
            (thread_id, max(1, min(limit, 500))),
        ).fetchall()
        return [dict(r) for r in rows]


def add_message(thread_id: int, role: str, content: str, meta: Any = None) -> dict[str, Any]:
    now = utc_now()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO chat_messages(thread_id,role,content,meta,created_at) VALUES(?,?,?,?,?)",
            (thread_id, role, content, json.dumps(meta, ensure_ascii=False) if meta is not None else None, now),
        )
        conn.execute("UPDATE chat_threads SET updated_at=? WHERE id=?", (now, thread_id))
        return dict(conn.execute("SELECT * FROM chat_messages WHERE id=?", (cur.lastrowid,)).fetchone())


# ---------- казначейство ----------
PAYMENT_FIELDS = (
    "request_date", "due_date", "counterparty", "inn", "amount", "purpose",
    "project", "expense_article", "invoice_number", "invoice_url", "initiator",
    "priority", "note", "bank_bic", "bank_account", "bank_name",
)

# Статусы очереди на реальную оплату (исполнитель — агент с доступом к банку).
PAY_STATUSES = {"none", "queued", "in_progress", "paid", "failed"}

_PAYMENT_SELECT = (
    "SELECT p.*, u.name AS created_by_name, pu.name AS pay_requested_by_name, "
    "r.number AS register_number, r.status AS register_status "
    "FROM payment_requests p "
    "LEFT JOIN users u ON u.id=p.created_by "
    "LEFT JOIN users pu ON pu.id=p.pay_requested_by "
    "LEFT JOIN payment_registers r ON r.id=p.register_id"
)


def _payment(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    if not row:
        return None
    d = dict(row)
    d["number"] = "З-%04d" % int(d.get("id") or 0)
    d["selected"] = bool(d.get("selected"))
    if str(d.get("pay_status") or "") not in PAY_STATUSES:
        d["pay_status"] = "none"
    return d


def list_payment_requests(status: Optional[str] = None) -> list[dict[str, Any]]:
    with db() as conn:
        sql = _PAYMENT_SELECT
        params: tuple[Any, ...] = ()
        if status in {"pending", "paid", "rejected"}:
            sql += " WHERE p.status=?"
            params = (status,)
        sql += (" ORDER BY CASE p.status WHEN 'pending' THEN 0 WHEN 'paid' THEN 1 ELSE 2 END, "
                "p.due_date IS NULL, p.due_date, p.id DESC")
        return [_payment(r) for r in conn.execute(sql, params).fetchall()]


def get_payment_request(request_id: int) -> Optional[dict[str, Any]]:
    with db() as conn:
        row = conn.execute(_PAYMENT_SELECT + " WHERE p.id=?", (request_id,)).fetchone()
        return _payment(row)


def create_payment_request(data: dict[str, Any], user_id: int) -> dict[str, Any]:
    now = utc_now()
    values = {k: data.get(k) for k in PAYMENT_FIELDS}
    if not values.get("request_date"):
        values["request_date"] = datetime.now(timezone.utc).astimezone().date().isoformat()
    values["counterparty"] = (values.get("counterparty") or "").strip()[:200]
    values["amount"] = float(values.get("amount") or 0)
    values["priority"] = values.get("priority") if values.get("priority") in {"low", "normal", "high"} else "normal"
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO payment_requests(" + ",".join(PAYMENT_FIELDS) + ",created_at,updated_at,created_by,status) "
            "VALUES(" + ",".join(["?"] * len(PAYMENT_FIELDS)) + ",?,?,?,?)",
            tuple(values[k] for k in PAYMENT_FIELDS) + (now, now, user_id, "pending"),
        )
        return _payment(conn.execute("SELECT * FROM payment_requests WHERE id=?", (cur.lastrowid,)).fetchone())


def update_payment_request(request_id: int, data: dict[str, Any]) -> Optional[dict[str, Any]]:
    fields = [k for k in PAYMENT_FIELDS if k in data]
    if not fields:
        return get_payment_request(request_id)
    vals = []
    for k in fields:
        v = data[k]
        if k == "amount":
            v = float(v or 0)
        vals.append(v)
    with db() as conn:
        conn.execute(
            "UPDATE payment_requests SET " + ",".join(k + "=?" for k in fields) + ",updated_at=? WHERE id=?",
            tuple(vals) + (utc_now(), request_id),
        )
        return _payment(conn.execute("SELECT * FROM payment_requests WHERE id=?", (request_id,)).fetchone())


def list_counterparties(limit: int = 500) -> list[dict[str, Any]]:
    """Справочник контрагентов из истории заявок: ИНН, банковские реквизиты, последние проект/статья."""
    with db() as conn:
        rows = conn.execute(
            "SELECT counterparty, inn, bank_bic, bank_account, bank_name, project, expense_article, "
            "amount, request_date, MAX(id) AS last_id, COUNT(*) AS uses "
            "FROM payment_requests WHERE counterparty IS NOT NULL AND TRIM(counterparty) <> '' "
            "GROUP BY LOWER(TRIM(counterparty)), COALESCE(inn,'') ORDER BY last_id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    result = []
    for row in rows:
        d = dict(row)
        d["uses"] = int(d.get("uses") or 0)
        result.append(d)
    return result


def get_payment_request_by_note(note: str) -> Optional[dict[str, Any]]:
    """Заявка по внешнему ключу (note) — для идемпотентного импорта из бота/казначейства."""
    note = (note or "").strip()
    if not note:
        return None
    with db() as conn:
        row = conn.execute("SELECT * FROM payment_requests WHERE note=? ORDER BY id LIMIT 1", (note,)).fetchone()
    return _payment(row) if row else None


def ingest_payment_request(item: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
    """Создать или обновить заявку из внешней системы по ключу note.

    Возвращает ("created"|"updated", заявка). Статус paid проставляет отметку оплаты.
    """
    note = (item.get("note") or "").strip()
    if not note:
        raise ValueError("note обязателен для идемпотентного импорта")
    now = utc_now()
    status = str(item.get("status") or "pending")
    if status not in {"pending", "paid", "cancelled"}:
        status = "pending"
    paid_at = (item.get("paid_at") or now) if status == "paid" else None
    paid_amount = item.get("paid_amount") if status == "paid" else None
    if status == "paid" and paid_amount is None:
        paid_amount = float(item.get("amount") or 0)
    pay_status = "paid" if status == "paid" else ("none" if status == "cancelled" else str(item.get("pay_status") or "none"))
    values = {k: item.get(k) for k in PAYMENT_FIELDS}
    values["note"] = note
    values["counterparty"] = (values.get("counterparty") or "").strip()
    values["amount"] = float(values.get("amount") or 0)
    values["priority"] = values.get("priority") if values.get("priority") in {"low", "normal", "high"} else "normal"
    if not values.get("request_date"):
        values["request_date"] = datetime.now(timezone.utc).astimezone().date().isoformat()
    existing = get_payment_request_by_note(note)
    with db() as conn:
        if existing:
            fields = [k for k in PAYMENT_FIELDS if k != "invoice_url" or values[k]]
            sets = ",".join(k + "=?" for k in fields) + ",status=?,paid_at=?,paid_amount=?,pay_status=?,updated_at=?"
            conn.execute(
                "UPDATE payment_requests SET " + sets + " WHERE id=?",
                tuple(values[k] for k in fields) + (status, paid_at, paid_amount, pay_status, now, existing["id"]),
            )
            row = conn.execute("SELECT * FROM payment_requests WHERE id=?", (existing["id"],)).fetchone()
            return "updated", _payment(row)
        cur = conn.execute(
            "INSERT INTO payment_requests(" + ",".join(PAYMENT_FIELDS) + ",created_at,updated_at,created_by,status,paid_at,paid_amount,pay_status) "
            "VALUES(" + ",".join(["?"] * len(PAYMENT_FIELDS)) + ",?,?,?,?,?,?,?)",
            tuple(values[k] for k in PAYMENT_FIELDS) + (now, now, None, status, paid_at, paid_amount, pay_status),
        )
        row = conn.execute("SELECT * FROM payment_requests WHERE id=?", (cur.lastrowid,)).fetchone()
        return "created", _payment(row)


def set_payment_status(request_id: int, status: str, *, paid_at: Optional[str] = None,
                       paid_amount: Optional[float] = None, paid_bank_doc_id: Optional[str] = None,
                       bank_number: Optional[str] = None) -> Optional[dict[str, Any]]:
    if status not in {"pending", "paid", "rejected"}:
        raise ValueError("Неизвестный статус")
    # Ручная отметка/автосверка/откат синхронизируют и очередь на реальную оплату:
    # оплачено → pay_status='paid', возврат/отклонение → очередь сбрасывается.
    pay_status = "paid" if status == "paid" else "none"
    with db() as conn:
        conn.execute(
            "UPDATE payment_requests SET status=?,paid_at=?,paid_amount=?,paid_bank_doc_id=?,bank_number=?,"
            "pay_status=?,pay_error=NULL,"
            "pay_requested_at=CASE WHEN ?='paid' THEN pay_requested_at ELSE NULL END,"
            "pay_requested_by=CASE WHEN ?='paid' THEN pay_requested_by ELSE NULL END,"
            "updated_at=? WHERE id=?",
            (status, paid_at if status == "paid" else None,
             paid_amount if status == "paid" else None,
             paid_bank_doc_id if status == "paid" else None,
             bank_number if status == "paid" else None,
             pay_status, pay_status, pay_status,
             utc_now(), request_id),
        )
        row = conn.execute("SELECT register_id FROM payment_requests WHERE id=?", (request_id,)).fetchone()
        if row and row["register_id"]:
            _refresh_register_status(conn, int(row["register_id"]))
        return _payment(conn.execute("SELECT * FROM payment_requests WHERE id=?", (request_id,)).fetchone())


# ---------- очередь на реальную оплату (исполнитель — агент) ----------
def enqueue_payment(request_id: int, user_id: int) -> Optional[dict[str, Any]]:
    """Ставит заявку в очередь. Только из согласованного реестра.

    Согласование реестра = разрешение на оплату, поэтому заявка без
    согласованного реестра в очередь не попадает.
    """
    now = utc_now()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT p.register_id, p.pay_status, r.status AS reg_status FROM payment_requests p "
            "LEFT JOIN payment_registers r ON r.id=p.register_id WHERE p.id=?",
            (request_id,),
        ).fetchone()
        if not row:
            return None
        if conn.execute("SELECT 1 FROM alfa_orders WHERE request_id=?", (request_id,)).fetchone():
            raise ValueError("Заявка уже передана в Альфа API. Проверьте статус поручения")
        if row["pay_status"] in ("queued", "in_progress", "paid"):
            raise ValueError("Заявка уже передана на оплату")
        if row["register_id"] and row["reg_status"] not in ("approved", "paid"):
            raise ValueError("Реестр не согласован — оплата невозможна")
        cur = conn.execute(
            "UPDATE payment_requests SET pay_status='queued',pay_requested_at=?,pay_requested_by=?,"
            "pay_error=NULL,updated_at=? WHERE id=? AND status='pending'",
            (now, user_id, now, request_id),
        )
        if cur.rowcount == 0:
            if not conn.execute("SELECT 1 FROM payment_requests WHERE id=?", (request_id,)).fetchone():
                return None
            raise ValueError("Заявка не к оплате")
    return get_payment_request(request_id)


def list_pay_queue() -> list[dict[str, Any]]:
    """Заявки, которые ждут исполнителя или уже исполняются."""
    with db() as conn:
        rows = conn.execute(
            _PAYMENT_SELECT + " WHERE p.pay_status IN ('queued','in_progress') "
            "ORDER BY p.pay_requested_at IS NULL, p.pay_requested_at, p.id"
        ).fetchall()
        return [_payment(r) for r in rows]


def claim_payment(request_id: int) -> Optional[dict[str, Any]]:
    """Исполнитель берёт заявку из очереди: pay_status='in_progress'."""
    now = utc_now()
    with db() as conn:
        cur = conn.execute(
            "UPDATE payment_requests SET pay_status='in_progress',updated_at=? "
            "WHERE id=? AND pay_status='queued'",
            (now, request_id),
        )
        if cur.rowcount == 0:
            if not conn.execute("SELECT 1 FROM payment_requests WHERE id=?", (request_id,)).fetchone():
                return None
            raise ValueError("Заявка не в очереди")
    return get_payment_request(request_id)


def finish_payment(request_id: int, ok: bool, error: str = "") -> Optional[dict[str, Any]]:
    """Результат исполнителя: оплачено (status='paid') или ошибка (pay_status='failed')."""
    now = utc_now()
    with db() as conn:
        row = conn.execute("SELECT * FROM payment_requests WHERE id=?", (request_id,)).fetchone()
        if not row:
            return None
        if ok:
            paid_at = datetime.now(timezone.utc).astimezone().date().isoformat()
            conn.execute(
                "UPDATE payment_requests SET status='paid',pay_status='paid',pay_error=NULL,"
                "paid_at=?,paid_amount=?,paid_bank_doc_id=NULL,bank_number=?,updated_at=? WHERE id=?",
                (paid_at, float(row["amount"] or 0), "агент", now, request_id),
            )
            if row["register_id"]:
                _refresh_register_status(conn, int(row["register_id"]))
        else:
            message = (error or "Ошибка оплаты").strip()[:1000]
            conn.execute(
                "UPDATE payment_requests SET pay_status='failed',pay_error=?,updated_at=? WHERE id=?",
                (message, now, request_id),
            )
    return get_payment_request(request_id)


def used_bank_doc_ids() -> set[str]:
    with db() as conn:
        rows = conn.execute("SELECT paid_bank_doc_id FROM payment_requests WHERE status='paid' AND paid_bank_doc_id IS NOT NULL").fetchall()
        return {r["paid_bank_doc_id"] for r in rows}


def delete_payment_request(request_id: int) -> bool:
    with db() as conn:
        cur = conn.execute("DELETE FROM payment_requests WHERE id=?", (request_id,))
        return cur.rowcount > 0


# ---------- реестры на оплату (ЗРС) ----------
REGISTER_STATUSES = {"pending", "approved", "rejected", "paid"}
REGISTER_ACTIVE = {"pending", "approved"}


def _refresh_register_status(conn: sqlite3.Connection, register_id: int) -> None:
    """Автостатус реестра: все заявки оплачены → paid; оплата откатилась → approved."""
    reg = conn.execute("SELECT status FROM payment_registers WHERE id=?", (register_id,)).fetchone()
    if not reg or reg["status"] == "rejected":
        return
    rows = conn.execute("SELECT status FROM payment_requests WHERE register_id=?", (register_id,)).fetchall()
    statuses = [r["status"] for r in rows]
    if not statuses:
        return
    if all(s == "paid" for s in statuses):
        target = "paid"
    elif reg["status"] == "paid" and any(s != "paid" for s in statuses):
        target = "approved"
    else:
        return
    if target != reg["status"]:
        conn.execute("UPDATE payment_registers SET status=? WHERE id=?", (target, register_id))


def set_payment_selected(ids: list[int], selected: bool) -> int:
    """Помечает заявки выбранными/нет. Возвращает число изменённых строк."""
    clean = sorted({int(i) for i in ids if str(i).strip().lstrip("-").isdigit()})
    if not clean:
        return 0
    placeholders = ",".join(["?"] * len(clean))
    with db() as conn:
        cur = conn.execute(
            f"UPDATE payment_requests SET selected=? WHERE id IN ({placeholders})",
            (1 if selected else 0, *clean),
        )
        return cur.rowcount


def _next_register_number(conn: sqlite3.Connection, year: str) -> str:
    prefix = f"РП-{year}-"
    rows = conn.execute("SELECT number FROM payment_registers WHERE number LIKE ?", (prefix + "%",)).fetchall()
    max_n = 0
    for row in rows:
        try:
            max_n = max(max_n, int(str(row["number"]).rsplit("-", 1)[-1]))
        except (TypeError, ValueError):
            continue
    return f"{prefix}{max_n + 1:04d}"


def _register(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    if not row:
        return None
    d = dict(row)
    try:
        items = json.loads(d.get("requests_json") or "[]")
    except (TypeError, ValueError):
        items = []
    d["items"] = items if isinstance(items, list) else []
    d["requests_count"] = len(d["items"])
    d["total"] = round(float(d.get("total") or 0), 2)
    return d


def create_payment_register(ids: list[int], user_id: int) -> dict[str, Any]:
    """Создаёт реестр РП-ГГГГ-NNNN по выбранным заявкам к оплате."""
    clean = sorted({int(i) for i in ids})
    if not clean:
        raise ValueError("Не выбраны заявки")
    placeholders = ",".join(["?"] * len(clean))
    with db() as conn:
        rows = conn.execute(f"SELECT * FROM payment_requests WHERE id IN ({placeholders})", clean).fetchall()
        found = {int(r["id"]): r for r in rows}
        missing = [i for i in clean if i not in found]
        if missing:
            raise ValueError("Заявки не найдены: " + ", ".join("З-%04d" % i for i in missing))
        not_pending = [i for i in clean if found[i]["status"] != "pending"]
        if not_pending:
            raise ValueError("Уже не к оплате: " + ", ".join("З-%04d" % i for i in not_pending))
        busy = [i for i in clean if found[i]["register_id"]]
        if busy:
            raise ValueError("Уже в реестре на оплату: " + ", ".join("З-%04d" % i for i in busy))
        now = utc_now()
        total = round(sum(float(found[i]["amount"] or 0) for i in clean), 2)
        items = []
        for i in clean:
            item = _payment(found[i]) or {}
            item["selected"] = False
            items.append(item)
        number = _next_register_number(conn, now[:4])
        cur = conn.execute(
            "INSERT INTO payment_registers(number,created_at,created_by,status,total,requests_json) "
            "VALUES(?,?,?,?,?,?)",
            (number, now, user_id, "pending", total, json.dumps(items, ensure_ascii=False)),
        )
        register_id = cur.lastrowid
        conn.execute(
            f"UPDATE payment_requests SET register_id=?, selected=0 WHERE id IN ({placeholders})",
            (register_id, *clean),
        )
        row = conn.execute(
            "SELECT r.*, u.name AS created_by_name FROM payment_registers r "
            "LEFT JOIN users u ON u.id=r.created_by WHERE r.id=?", (register_id,)
        ).fetchone()
        return _register(row)  # type: ignore[return-value]


def list_payment_registers(status: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
    with db() as conn:
        sql = (
            "SELECT r.*, u.name AS created_by_name, d.name AS decided_by_name "
            "FROM payment_registers r "
            "LEFT JOIN users u ON u.id=r.created_by "
            "LEFT JOIN users d ON d.id=r.decided_by"
        )
        params: tuple[Any, ...] = ()
        if status in REGISTER_STATUSES:
            sql += " WHERE r.status=?"
            params = (status,)
        sql += " ORDER BY r.id DESC LIMIT ?"
        params += (max(1, min(int(limit), 500)),)
        return [_register(r) for r in conn.execute(sql, params).fetchall()]  # type: ignore[misc]


def get_payment_register(register_id: int) -> Optional[dict[str, Any]]:
    with db() as conn:
        row = conn.execute(
            "SELECT r.*, u.name AS created_by_name, d.name AS decided_by_name "
            "FROM payment_registers r "
            "LEFT JOIN users u ON u.id=r.created_by "
            "LEFT JOIN users d ON d.id=r.decided_by WHERE r.id=?", (register_id,)
        ).fetchone()
        return _register(row)


def decide_payment_register(register_id: int, decision: str, comment: str, user_id: int) -> Optional[dict[str, Any]]:
    """Согласование реестра: approve → «к оплате в банке», reject → заявки освобождаются."""
    if decision not in {"approve", "reject"}:
        raise ValueError("Решение должно быть approve или reject")
    with db() as conn:
        row = conn.execute("SELECT * FROM payment_registers WHERE id=?", (register_id,)).fetchone()
        if not row:
            return None
        if row["status"] != "pending":
            raise ValueError("Реестр уже рассмотрен")
        status = "approved" if decision == "approve" else "rejected"
        now = utc_now()
        conn.execute(
            "UPDATE payment_registers SET status=?,decided_by=?,decided_at=?,comment=? WHERE id=?",
            (status, user_id, now, (comment or "").strip()[:2000] or None, register_id),
        )
        if decision == "reject":
            conn.execute("UPDATE payment_requests SET register_id=NULL, selected=0 WHERE register_id=?", (register_id,))
        updated = conn.execute(
            "SELECT r.*, u.name AS created_by_name, d.name AS decided_by_name "
            "FROM payment_registers r "
            "LEFT JOIN users u ON u.id=r.created_by "
            "LEFT JOIN users d ON d.id=r.decided_by WHERE r.id=?", (register_id,)
        ).fetchone()
        return _register(updated)


# ---------- приглашения ----------
def create_invite(email: str, name: str, role: str, token_hash: str,
                  created_by: int, ttl_hours: int = 168) -> dict[str, Any]:
    import time
    email = (email or "").strip().lower()
    name = (name or "").strip()[:120]
    if "@" not in email or len(email) > 160:
        raise ValueError("Некорректный email")
    if role not in {"owner", "accountant", "driver", "viewer", "logist"}:
        raise ValueError("Неизвестная роль")
    with db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise ValueError("Пользователь с таким email уже существует")
        if conn.execute("SELECT 1 FROM invites WHERE email=? AND used_at IS NULL AND expires_at > ?", (email, time.time())).fetchone():
            raise ValueError("Активное приглашение для этого email уже есть")
        now = utc_now()
        cur = conn.execute(
            "INSERT INTO invites(email,name,role,token_hash,created_by,created_at,expires_at) VALUES(?,?,?,?,?,?,?)",
            (email, name or email.split("@")[0], role, token_hash, created_by, now, time.time() + max(1, ttl_hours) * 3600),
        )
        return dict(conn.execute("SELECT * FROM invites WHERE id=?", (cur.lastrowid,)).fetchone())


def list_invites() -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute(
            "SELECT i.*, u.name AS created_by_name FROM invites i LEFT JOIN users u ON u.id=i.created_by "
            "ORDER BY i.id DESC LIMIT 100"
        ).fetchall()
        return [dict(r) for r in rows]


def get_invite_by_token_hash(token_hash: str) -> Optional[dict[str, Any]]:
    import time
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM invites WHERE token_hash=? AND used_at IS NULL AND expires_at > ?",
            (token_hash, time.time()),
        ).fetchone()
        return row_to_dict(row)


def get_invite(invite_id: int) -> Optional[dict[str, Any]]:
    with db() as conn:
        return row_to_dict(conn.execute("SELECT * FROM invites WHERE id=?", (invite_id,)).fetchone())


def accept_invite(invite_id: int, password: str, name: Optional[str] = None) -> dict[str, Any]:
    error = validate_password(password)
    if error:
        raise ValueError(error)
    import time
    now = utc_now()
    with db() as conn:
        inv = conn.execute("SELECT * FROM invites WHERE id=?", (invite_id,)).fetchone()
        if not inv or inv["used_at"] or float(inv["expires_at"]) <= time.time():
            raise ValueError("Приглашение недействительно или истекло")
        email = inv["email"].strip().lower()
        if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise ValueError("Пользователь с таким email уже существует")
        display_name = (name or inv["name"] or email.split("@")[0]).strip()[:120]
        cur = conn.execute(
            "INSERT INTO users(email,name,role,password_hash,is_active,must_change,created_at) VALUES(?,?,?,?,1,0,?)",
            (email, display_name, inv["role"], hash_password(password), now),
        )
        user_id = cur.lastrowid
        conn.execute("UPDATE invites SET used_at=?, used_by=? WHERE id=?", (now, user_id, invite_id))
        return dict(conn.execute("SELECT id,email,name,role,is_active,must_change,created_at FROM users WHERE id=?", (user_id,)).fetchone())


def delete_invite(invite_id: int) -> bool:
    with db() as conn:
        cur = conn.execute("DELETE FROM invites WHERE id=? AND used_at IS NULL", (invite_id,))
        return cur.rowcount > 0

def data_health() -> dict[str, Any]:
    """Сводка по данным: объём, полнота, качество, свежесть (DPO-метрики)."""
    with db() as conn:
        def one(sql, params=()):
            row = conn.execute(sql, params).fetchone()
            return row[0] if row else 0

        shifts_total = one("SELECT COUNT(*) FROM shifts")
        shifts_daily = one("SELECT COUNT(*) FROM shifts WHERE hours<=24")
        hours_daily = one("SELECT COALESCE(SUM(hours),0) FROM shifts WHERE hours<=24")
        shifts_monthly = one("SELECT COUNT(*) FROM shifts WHERE hours>24")
        shifts_approved = one("SELECT COUNT(*) FROM shifts WHERE status='approved'")
        hours = one("SELECT COALESCE(SUM(hours),0) FROM shifts")
        shifts_amount = one("SELECT COALESCE(SUM(amount),0) FROM shifts")
        requests_total = one("SELECT COUNT(*) FROM payment_requests")
        requests_in_register = one("SELECT COUNT(*) FROM payment_requests WHERE register_id IS NOT NULL")
        requests_paid = one("SELECT COUNT(*) FROM payment_requests WHERE status='paid'")
        registers_total = one("SELECT COUNT(*) FROM payment_registers")
        rules_total = one("SELECT COUNT(*) FROM autopay_rules")
        rules_active = one("SELECT COUNT(*) FROM autopay_rules WHERE status IN ('active','ok') AND contract_status='verified'")
        occ_total = one("SELECT COUNT(*) FROM autopay_occurrences")
        occ_blocked = one("SELECT COUNT(*) FROM autopay_occurrences WHERE status='blocked'")
        checks_total = one("SELECT COUNT(*) FROM autopay_checks")
        users_total = one("SELECT COUNT(*) FROM users WHERE is_active=1")
        drivers = one("SELECT COUNT(*) FROM users WHERE role='driver' AND is_active=1")
        logist = one("SELECT COUNT(*) FROM users WHERE role='logist' AND is_active=1")
        last_shift = one("SELECT MAX(created_at) FROM shifts")
        last_request = one("SELECT MAX(created_at) FROM payment_requests")
        last_occ = one("SELECT MAX(updated_at) FROM autopay_occurrences")
        last_check = one("SELECT MAX(created_at) FROM autopay_checks")

    def pct(part, whole):
        return round(part / whole * 100, 1) if whole else 0.0

    return {
        "volumes": {
            "shifts": shifts_total, "hours": round(float(hours), 1),
            "shifts_daily": shifts_daily, "hours_daily": round(float(hours_daily), 1),
            "shifts_monthly": shifts_monthly,
            "shifts_amount": round(float(shifts_amount), 2),
            "requests": requests_total, "registers": registers_total,
            "rules": rules_total, "occurrences": occ_total,
            "users": users_total, "drivers": drivers, "logist": logist,
        },
        "quality": {
            "shifts_approved_pct": pct(shifts_approved, shifts_total),
            "requests_in_register_pct": pct(requests_in_register, requests_total),
            "requests_paid_pct": pct(requests_paid, requests_total),
            "rules_verified_pct": pct(rules_active, rules_total),
            "occurrences_blocked": occ_blocked,
            "checks_recorded": checks_total,
        },
        "freshness": {
            "last_shift": last_shift, "last_request": last_request,
            "last_occurrence": last_occ, "last_check": last_check,
        },
    }

def log_correction(process: str, object_ref: str, field: str, before: Any, after: Any,
                   user_id: int | None = None) -> None:
    """Фиксирует правку человека: траектория для петли качества (Loop Engineering)."""
    with db() as conn:
        name = None
        if user_id:
            row = conn.execute("SELECT name FROM users WHERE id=?", (user_id,)).fetchone()
            name = row["name"] if row else None
        conn.execute(
            "INSERT INTO ai_corrections(process,object_ref,field,before_value,after_value,user_id,user_name,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (process, str(object_ref)[:80], field[:40], str(before)[:120], str(after)[:120], user_id, name, utc_now()),
        )


def ai_loop_stats(days: int = 30) -> dict[str, Any]:
    """Статистика петли: сколько правок, какие поля, кто правит, тренд по неделям."""
    with db() as conn:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        by_process = [dict(r) for r in conn.execute(
            "SELECT process, COUNT(*) n FROM ai_corrections WHERE created_at>=? GROUP BY process ORDER BY n DESC",
            (since,)).fetchall()]
        by_field = [dict(r) for r in conn.execute(
            "SELECT process, field, COUNT(*) n FROM ai_corrections WHERE created_at>=? "
            "GROUP BY process, field ORDER BY n DESC LIMIT 10", (since,)).fetchall()]
        by_week = [dict(r) for r in conn.execute(
            "SELECT substr(created_at,1,10) d, COUNT(*) n FROM ai_corrections WHERE created_at>=? "
            "GROUP BY d ORDER BY d DESC LIMIT 14", (since,)).fetchall()]
        total = conn.execute("SELECT COUNT(*) FROM ai_corrections").fetchone()[0]
        shifts = conn.execute("SELECT COUNT(*) FROM shifts").fetchone()[0]
        recent = [dict(r) for r in conn.execute(
            "SELECT process, object_ref, field, before_value, after_value, user_name, created_at "
            "FROM ai_corrections ORDER BY id DESC LIMIT 10").fetchall()]
    return {"days": days, "total": total, "by_process": by_process, "by_field": by_field,
            "by_day": by_week, "recent": recent, "shifts_total": shifts,
            "correction_rate": round(total / shifts * 100, 1) if shifts else 0.0}

def self_improve_report() -> dict[str, Any]:
    """Срез по всем разделам платформы: где люди правят систему и что улучшать.

    Раздел = блок платформы. Для каждого считаем объём данных, признаки проблем
    и «трение» (правки, отказы, блокировки) — из этого строится дневной план улучшений.
    """
    with db() as conn:
        def one(sql, params=()):
            row = conn.execute(sql, params).fetchone()
            return row[0] if row else 0

        sections: list[dict[str, Any]] = []

        # Смены
        shifts = one("SELECT COUNT(*) FROM shifts")
        shifts_approved = one("SELECT COUNT(*) FROM shifts WHERE status='approved'")
        shifts_corr = one("SELECT COUNT(*) FROM ai_corrections WHERE process='shifts'")
        sections.append({
            "section": "Смены и ЗП", "objects": shifts,
            "quality": round(shifts_approved / shifts * 100, 1) if shifts else 0.0,
            "friction": shifts_corr,
            "signal": "правки часов логистом" if shifts_corr else "правок нет",
            "idea": "валидатор часов по путевым" if shifts_corr else "следить за первыми правками",
        })

        # Платежи
        reqs = one("SELECT COUNT(*) FROM payment_requests")
        paid = one("SELECT COUNT(*) FROM payment_requests WHERE status='paid'")
        cancelled = one("SELECT COUNT(*) FROM payment_requests WHERE status='cancelled'")
        regs = one("SELECT COUNT(*) FROM payment_registers")
        sections.append({
            "section": "Платежи и реестры", "objects": reqs,
            "quality": round(paid / reqs * 100, 1) if reqs else 0.0,
            "friction": cancelled,
            "signal": f"отменено заявок: {cancelled}" if cancelled else "отмен нет",
            "idea": "автопроверка дублей до постановки в реестр" if cancelled else "контроль сроков",
        })

        # Автопилот
        rules = one("SELECT COUNT(*) FROM autopay_rules")
        verified = one("SELECT COUNT(*) FROM autopay_rules WHERE contract_status='verified'")
        occ = one("SELECT COUNT(*) FROM autopay_occurrences")
        blocked = one("SELECT COUNT(*) FROM autopay_occurrences WHERE status='blocked'")
        checks = one("SELECT COUNT(*) FROM autopay_checks") if conn.execute(
            "SELECT name FROM sqlite_master WHERE name='autopay_checks'").fetchone() else 0
        sections.append({
            "section": "Автопилот платежей", "objects": occ,
            "quality": round(verified / rules * 100, 1) if rules else 0.0,
            "friction": blocked,
            "signal": f"заблокировано событий: {blocked}, проверок: {checks}",
            "idea": "добрать договоры и проверки для заблокированных правил",
        })

        # Чат с AI
        threads = one("SELECT COUNT(*) FROM chat_threads")
        messages = one("SELECT COUNT(*) FROM chat_messages")
        sections.append({
            "section": "Чат с AI", "objects": messages,
            "quality": 0.0, "friction": 0,
            "signal": f"диалогов: {threads}",
            "idea": "добавить оценку ответов (👍/👎) и учиться на ней",
        })

        # Данные
        corr_total = one("SELECT COUNT(*) FROM ai_corrections")
        sections.append({
            "section": "Данные и метрики", "objects": sections[0]["objects"] + reqs,
            "quality": 0.0, "friction": corr_total,
            "signal": f"всего правок: {corr_total}",
            "idea": "недельный пересчёт точности на eval-наборе",
        })

    total_friction = sum(s["friction"] for s in sections)
    return {"sections": sections, "total_friction": total_friction,
            "generated_at": utc_now()}
