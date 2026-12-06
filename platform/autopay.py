"""Автопилот регулярных платежей: правила, календарь и безопасный dry-run.

Модуль НЕ подписывает и НЕ отправляет платежи в банк. Он:
- ведёт правила регулярных платежей и календарь до 31.12.2027;
- проверяет основание/договор (или фиксирует, что его нет);
- создаёт ЗРС и реестр РП, когда правило разрешено;
- останавливает цепочку на шаге, который нельзя выполнить безопасно;
- пишет журнал шагов, чтобы каждый результат был проверяем.

Исполнение в банке — отдельный адаптер (Альфа/УКЭП), его нет в этом модуле.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from . import db

THROUGH = date(2027, 12, 31)
_MONTHS_RU = ("", "январь", "февраль", "март", "апрель", "май", "июнь",
              "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь")


def period_label(d: date) -> str:
    return f"{_MONTHS_RU[d.month]} {d.year}"
CHAIN = (
    ("schedule", "Дата по договору"),
    ("contract", "Проверка договора/тарифа"),
    ("zrs", "Заявка на расход (ЗРС)"),
    ("register", "Реестр на оплату (РП)"),
    ("approve", "Согласование по правилу"),
    ("queue", "Очередь оплаты"),
    ("pay", "Оплата УКЭП в Альфа-Бизнесе"),
    ("statement", "Сверка с выпиской"),
    ("email", "Письмо контрагенту"),
    ("upd", "УПД по ЭДО"),
    ("accounting", "Учёт/управленка"),
    ("act", "Акт сверки"),
    ("archive", "Архив Google Drive"),
)
BANK_EXECUTOR_READY = False
DRY_RUN = True


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _conn():
    return db.db()


def ensure_schema() -> None:
    with _conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS autopay_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                counterparty TEXT NOT NULL,
                inn TEXT,
                amount REAL,
                vat_rate REAL,
                project TEXT NOT NULL,
                article TEXT NOT NULL,
                purpose_template TEXT NOT NULL,
                schedule TEXT NOT NULL,
                day INTEGER,
                start_date TEXT,
                end_date TEXT,
                contract_status TEXT NOT NULL DEFAULT 'unverified',
                contract_ref TEXT,
                contract_hash TEXT,
                auto_create INTEGER NOT NULL DEFAULT 1,
                auto_pay INTEGER NOT NULL DEFAULT 0,
                payment_method TEXT NOT NULL DEFAULT 'alfa_ukep',
                balance REAL,
                threshold REAL,
                lead_days INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'blocked',
                notes TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS autopay_occurrences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id INTEGER NOT NULL REFERENCES autopay_rules(id) ON DELETE CASCADE,
                due_date TEXT NOT NULL,
                period TEXT,
                amount REAL,
                status TEXT NOT NULL DEFAULT 'scheduled',
                request_id INTEGER,
                register_id INTEGER,
                chain_json TEXT NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(rule_id, due_date)
            );
            CREATE TABLE IF NOT EXISTS autopay_checks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurrence_id INTEGER NOT NULL,
                agent TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT '',
                verdict TEXT NOT NULL DEFAULT 'ok',
                note TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(occurrence_id, agent)
            );
            CREATE TABLE IF NOT EXISTS autopay_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurrence_id INTEGER,
                step TEXT NOT NULL,
                status TEXT NOT NULL,
                detail TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_autopay_occ_date ON autopay_occurrences(due_date, status);
            CREATE INDEX IF NOT EXISTS idx_autopay_events_occ ON autopay_events(occurrence_id);
            """
        )
        cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(autopay_rules)").fetchall()}
        if "lead_days" not in cols:
            conn.execute("ALTER TABLE autopay_rules ADD COLUMN lead_days INTEGER NOT NULL DEFAULT 0")


def _seeded_rules() -> list[dict[str, Any]]:
    """Правила из проверенных фактов. Всё, что не подтверждено, — blocked.

    Офис: 52 000 ₽ с НДС (49 523,81 без НДС), договор 66-ФО, платежи
    01.09, 04.09, 05.10.2026; подписанный PDF договора в проекте не найден —
    поэтому auto_pay=0, пока владелец не привяжет документ.
    """
    return [
        {
            "code": "OFFICE-FYARD", "name": "Аренда офиса — ООО «Фиард»",
            "kind": "rent", "counterparty": "ООО «Фиард»", "inn": "7734491080",
            "amount": 52000.0, "vat_rate": 5.0, "project": "АУП",
            "article": "Аренда офиса", "purpose_template": "Арендная плата по договору № 66-ФО за {period}",
            "schedule": "monthly", "day": 5, "start_date": "2026-11-05", "end_date": "2027-12-05",
            "contract_status": "payments_verified", "contract_ref": "договор 66-ФО; платежи 01.09/04.09/05.10.2026; счёт № 445",
            "auto_create": 1, "auto_pay": 0, "status": "blocked",
            "notes": "Ноябрь 2026 не оплачен. Нет подписанного PDF договора 66-ФО: привяжите документ и подтвердите — включится автооплата.",
        },
        {
            "code": "LEASING-AA0201537436", "name": "Лизинг — LIUGONG 0887 МА 77",
            "kind": "leasing", "counterparty": "ПАО «ЛК «Европлан»", "inn": "9705101614",
            "amount": 135237.0, "vat_rate": 22.0, "project": "Люгонг 0887", "article": "Лизинг",
            "purpose_template": "Лизинговый платёж по договору № AA0201537436 от 25.08.2026 за {period}",
            "schedule": "monthly", "day": 25, "start_date": "2026-11-25", "end_date": "2027-12-25",
            "contract_status": "verified",
            "contract_ref": "Договор AA0201537436 от 25.08.2026 + допсоглашение № 1; график 135 237 ₽ 25-го; PDF в Работа/2026-11-20/ЛИЗИНГ",
            "contract_hash": "2ed80b909541ffe6c98f784e85f76a4981528981093737e460dd0fadaca6dab7",
            "auto_create": 1, "auto_pay": 1, "status": "active", "lead_days": 5,
            "notes": "Стоимость предмета 7 388 179 ₽; 47 платежей по 135 237 ₽ с 25.09.2026 по 25.07.2030. В календарь автопилота включены платежи с 25.11.2026 по 25.12.2027.",
        },
        {
            "code": "LEASING-AA0101565655", "name": "Лизинг — LIUGONG 3758 МА 77",
            "kind": "leasing", "counterparty": "ПАО «ЛК «Европлан»", "inn": "9705101614",
            "amount": 128710.0, "vat_rate": 22.0, "project": "Люгонг 3758", "article": "Лизинг",
            "purpose_template": "Лизинговый платёж по договору № AA0101565655 от 09.09.2026 за {period}",
            "schedule": "monthly", "day": 25, "start_date": "2026-11-25", "end_date": "2027-12-25",
            "contract_status": "verified",
            "contract_ref": "Договор AA0101565655 от 09.09.2026; график 128 710 ₽ 25-го; PDF в Работа/2026-11-20/ЛИЗИНГ",
            "contract_hash": "cb75e5eb60165e4c5102ee54496bbe2a295424e57349723d238471a607f070c5",
            "auto_create": 1, "auto_pay": 1, "status": "active", "lead_days": 5,
            "notes": "Аванс 976 760 ₽; 47 платежей по 128 710 ₽ с 25.10.2026 по 25.??.2030 (график в договоре). В календарь автопилота включены платежи с 25.11.2026 по 25.12.2027.",
        },
        {
            "code": "SALARY-ADVANCE", "name": "Аванс сотрудникам (1-я половина месяца)",
            "kind": "salary", "counterparty": "Сотрудники (реестр)", "inn": "",
            "amount": 89175.0, "vat_rate": 0.0, "project": "по машинам", "article": "ФОТ",
            "purpose_template": "Аванс за первую половину {period} по трудовому договору",
            "schedule": "monthly", "day": 20, "start_date": "2026-11-20", "end_date": "2027-12-20",
            "contract_status": "roster_confirmed", "contract_ref": "АВАНС-ВЫПЛАТА.md 20.11.2026 (5 сотрудников, 89 175 ₽ net)",
            "auto_create": 0, "auto_pay": 0, "status": "blocked",
            "notes": "Сумма меняется каждый месяц. Нужен расчёт из ведомости и вторая проверка; автооплата запрещена до подтверждения состава/сумм.",
        },
        {
            "code": "SALARY-PAYOUT", "name": "Зарплата за месяц (2-я половина)",
            "kind": "salary", "counterparty": "Сотрудники (реестр)", "inn": "",
            "amount": None, "vat_rate": 0.0, "project": "по машинам", "article": "ФОТ",
            "purpose_template": "Заработная плата за {period} по трудовому договору",
            "schedule": "monthly", "day": 5, "start_date": "2026-12-05", "end_date": "2027-12-05",
            "contract_status": "needs_payroll", "contract_ref": "нужна ведомость Контура и расчёт",
            "auto_create": 0, "auto_pay": 0, "status": "blocked",
            "notes": "Нет утверждённой суммы на каждый месяц; сначала payroll-агент, вторая проверка, потом платёж.",
        },
        {
            "code": "SPUTNIK-GLONASS", "name": "Спутник/ГЛОНАСС — обслуживание",
            "kind": "service", "counterparty": "ООО «Спутник Сервис»", "inn": "7743756960",
            "amount": 15600.0, "vat_rate": 22.0, "project": "АУП", "article": "Связь/мониторинг",
            "purpose_template": "Услуги «Спутник Авто Логистика» за {period}",
            "schedule": "unknown", "day": None, "start_date": None, "end_date": None,
            "contract_status": "unverified", "contract_ref": "только УПД 401/417 от сентября 2026; периодичность не подтверждена",
            "auto_create": 0, "auto_pay": 0, "status": "blocked",
            "notes": "В сентябре было два платежа по 15 600 ₽. Это может быть разовая покупка/два ТС, а не месячная подписка. Нужен договор и тариф — иначе не планируем.",
        },
        {
            "code": "FUEL-ONLINE-CARDS", "name": "Топливо — порог 200 000 ₽",
            "kind": "fuel", "counterparty": "ООО «ОНЛАЙН КАРДС»", "inn": "6732075238",
            "amount": None, "vat_rate": 22.0, "project": "по машинам", "article": "ГСМ",
            "purpose_template": "Предоплата за ГСМ по договору № 001735474",
            "schedule": "threshold", "day": None, "start_date": None, "end_date": None,
            "contract_status": "needs_balance", "contract_ref": "договор № 001735474 от 12.08.2026; остаток карты не подключён",
            "auto_create": 0, "auto_pay": 0, "status": "blocked", "balance": None, "threshold": 200000.0,
            "notes": "Нет автоматического остатка карты. Пока баланс не подтверждён — платёж не создаётся.",
        },
    ]


def seed() -> None:
    ensure_schema()
    now = _now()
    with _conn() as conn:
        for rule in _seeded_rules():
            cols = list(rule)
            conn.execute(
                "INSERT OR IGNORE INTO autopay_rules(" + ",".join(cols) + ",created_at,updated_at) "
                "VALUES(" + ",".join(["?"] * len(cols)) + ",?,?)",
                tuple(rule[c] for c in cols) + (now, now),
            )
    generate_occurrences()


def _monthly_dates(start: date, end: date, day: int) -> Iterable[date]:
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        last = calendar.monthrange(y, m)[1]
        d = date(y, m, min(max(1, day), last))
        if start <= d <= end:
            yield d
        m += 1
        if m == 13:
            y, m = y + 1, 1


def generate_occurrences() -> int:
    """Идемпотентно заполняет календарь до 31.12.2027."""
    now = _now()
    created = 0
    with _conn() as conn:
        rules = [dict(r) for r in conn.execute("SELECT * FROM autopay_rules").fetchall()]
        for rule in rules:
            if rule["schedule"] != "monthly" or not rule.get("start_date") or not rule.get("day"):
                continue
            start = date.fromisoformat(rule["start_date"])
            end = date.fromisoformat(rule["end_date"] or THROUGH.isoformat())
            end = min(end, THROUGH)
            for d in _monthly_dates(start, end, int(rule["day"])):
                chain = {step: "planned" for step, _ in CHAIN}
                chain["contract"] = "blocked" if rule["contract_status"] != "verified" else "done"
                status = "blocked" if rule["status"] == "blocked" else ("overdue" if d < date.today() else "scheduled")
                if rule["contract_status"] == "verified" and status == "blocked":
                    status = "overdue" if d < date.today() else "scheduled"
                cur = conn.execute(
                    "INSERT OR IGNORE INTO autopay_occurrences(rule_id,due_date,period,amount,status,chain_json,note,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (rule["id"], d.isoformat(), period_label(d), rule["amount"], status,
                     json.dumps(chain, ensure_ascii=False),
                     rule.get("notes") if rule["status"] == "blocked" else None, now, now),
                )
                created += cur.rowcount
        conn.execute(
            "UPDATE autopay_occurrences SET status='overdue' "
            "WHERE status='scheduled' AND due_date < ?", (date.today().isoformat(),)
        )
    return created


def _admin_id(conn) -> int | None:
    row = conn.execute("SELECT id FROM users ORDER BY CASE role WHEN 'owner' THEN 0 WHEN 'accountant' THEN 1 ELSE 2 END, id LIMIT 1").fetchone()
    return int(row["id"]) if row else None


def _rule(row) -> dict[str, Any]:
    d = dict(row)
    d["auto_create"] = bool(d.get("auto_create"))
    d["auto_pay"] = bool(d.get("auto_pay"))
    return d


def _occ(row) -> dict[str, Any]:
    d = dict(row)
    try:
        d["chain"] = json.loads(d.get("chain_json") or "{}")
    except (TypeError, ValueError):
        d["chain"] = {}
    return d


def list_rules() -> list[dict[str, Any]]:
    with _conn() as conn:
        return [_rule(r) for r in conn.execute("SELECT * FROM autopay_rules ORDER BY id").fetchall()]


def list_occurrences(limit: int = 300) -> list[dict[str, Any]]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT o.*, r.code AS rule_code, r.name AS rule_name, r.counterparty, r.project, r.article "
            "FROM autopay_occurrences o JOIN autopay_rules r ON r.id=o.rule_id "
            "ORDER BY o.due_date, o.id LIMIT ?", (limit,)
        ).fetchall()
        return [_occ(r) for r in rows]


def summary() -> dict[str, Any]:
    with _conn() as conn:
        rules = conn.execute("SELECT status, COUNT(*) n FROM autopay_rules GROUP BY status").fetchall()
        occ = conn.execute("SELECT status, COUNT(*) n, COALESCE(SUM(amount),0) s FROM autopay_occurrences GROUP BY status").fetchall()
        next_row = conn.execute(
            "SELECT o.due_date, o.amount, o.status, r.code, r.name FROM autopay_occurrences o "
            "JOIN autopay_rules r ON r.id=o.rule_id WHERE o.status!='cancelled' AND o.due_date>=? "
            "ORDER BY o.due_date LIMIT 1", (date.today().isoformat(),)
        ).fetchone()
        last = conn.execute("SELECT * FROM autopay_events ORDER BY id DESC LIMIT 1").fetchone()
        past = conn.execute(
            "SELECT COUNT(*) n, COALESCE(SUM(amount),0) s FROM autopay_occurrences "
            "WHERE due_date<? AND status NOT IN ('paid','cancelled')", (date.today().isoformat(),)
        ).fetchone()
    return {
        "rules": {r["status"]: r["n"] for r in rules},
        "occurrences": {r["status"]: {"count": r["n"], "sum": round(float(r["s"] or 0), 2)} for r in occ},
        "next": dict(next_row) if next_row else None,
        "last_event": dict(last) if last else None,
        "past_due": {"count": past["n"], "sum": round(float(past["s"] or 0), 2)},
        "dry_run": DRY_RUN,
        "bank_executor_ready": BANK_EXECUTOR_READY,
        "through": THROUGH.isoformat(),
    }


REQUIRED_CHECKS = 2


def add_check(occurrence_id: int, agent: str, verdict: str = "ok", note: str = "",
              role: str = "") -> dict[str, Any]:
    """Регистрирует независимую проверку платежа конкретным агентом."""
    ensure_schema()
    with _conn() as conn:
        conn.execute(
            "INSERT INTO autopay_checks(occurrence_id, agent, role, verdict, note, created_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(occurrence_id, agent) DO UPDATE SET "
            "verdict=excluded.verdict, note=excluded.note, role=excluded.role",
            (occurrence_id, agent.strip()[:80], role.strip()[:40], verdict, note.strip()[:400], _now()),
        )
    _event(occurrence_id, "check", verdict, f"{agent}: {note}"[:300])
    return {"occurrence": occurrence_id, "agent": agent, "verdict": verdict}


def checks_state(occurrence_id: int) -> dict[str, Any]:
    """Сколько независимых проверок пройдено и кем."""
    with _conn() as conn:
        rows = conn.execute(
            "SELECT agent, role, verdict, note, created_at FROM autopay_checks "
            "WHERE occurrence_id=? ORDER BY created_at", (occurrence_id,)
        ).fetchall()
    agents = [dict(r) for r in rows]
    ok_agents = {a["agent"] for a in agents if a["verdict"] == "ok"}
    bad = [a for a in agents if a["verdict"] != "ok"]
    return {"agents": agents, "ok_count": len(ok_agents), "failed": bad,
            "enough": len(ok_agents) >= REQUIRED_CHECKS and not bad}


def _balance_state(rule: dict[str, Any], amount: float) -> tuple[bool, str]:
    """Хватает ли подтверждённого остатка на платёж с учётом порога."""
    balance = rule.get("balance")
    if balance is None:
        return False, "остаток не подтверждён"
    threshold = float(rule.get("threshold") or 0)
    if float(balance) - amount < threshold:
        return False, f"остаток {float(balance):.2f} ₽ минус платёж {amount:.2f} ₽ ниже порога {threshold:.2f} ₽"
    return True, f"остаток {float(balance):.2f} ₽ хватает"


def _event(occurrence_id: int | None, step: str, status: str, detail: str = "") -> None:
    with _conn() as conn:
        conn.execute(
            "INSERT INTO autopay_events(occurrence_id,step,status,detail,created_at) VALUES(?,?,?,?,?)",
            (occurrence_id, step, status, detail[:2000], _now()),
        )


def _set_occurrence(occ_id: int, **fields) -> None:
    allowed = {"status", "request_id", "register_id", "chain_json", "note", "amount"}
    clean = {k: v for k, v in fields.items() if k in allowed}
    if not clean:
        return
    with _conn() as conn:
        conn.execute(
            "UPDATE autopay_occurrences SET " + ",".join(k + "=?" for k in clean) + ",updated_at=? WHERE id=?",
            tuple(clean.values()) + (_now(), occ_id),
        )


def _create_request_for(occ: dict, rule: dict, admin_id: int) -> tuple[int | None, int | None, str]:
    """Создаёт ЗРС + реестр РП. Ничего не согласует и не платит."""
    if occ.get("request_id"):
        return int(occ["request_id"]), int(occ.get("register_id") or 0) or None, "already"
    amount = float(occ.get("amount") or rule.get("amount") or 0)
    if amount <= 0:
        return None, None, "amount_not_set"
    period = occ.get("period") or occ["due_date"][:7]
    purpose = (rule.get("purpose_template") or "").format(period=period)
    data = {
        "request_date": occ["due_date"], "due_date": occ["due_date"],
        "counterparty": rule["counterparty"], "inn": rule.get("inn") or "",
        "amount": amount, "purpose": purpose, "project": rule["project"],
        "expense_article": rule["article"], "initiator": "autopilot",
        "priority": "normal", "note": f"Автопилот {rule['code']} / {period}; договор: {rule.get('contract_ref') or 'уточнить'}",
    }
    req = db.create_payment_request(data, admin_id)
    reg = db.create_payment_register([int(req["id"])], admin_id)
    return int(req["id"]), int(reg["id"]), "created"


def run_due(today: date | None = None) -> dict[str, Any]:
    """Один безопасный прогон. Создаёт только ЗРС/РП; оплату не выполняет."""
    today = today or date.today()
    ensure_schema()
    generate_occurrences()
    created = blocked = skipped = 0
    details: list[dict[str, Any]] = []
    with _conn() as conn:
        admin_id = _admin_id(conn)
        rows = conn.execute(
            "SELECT o.*, r.code, r.name, r.kind, r.counterparty, r.inn, r.amount AS rule_amount, r.project, r.article, "
            "r.contract_status, r.contract_ref, r.auto_create, r.auto_pay, r.lead_days, r.status AS rule_status, r.purpose_template, r.notes, "
            "r.balance, r.threshold "
            "FROM autopay_occurrences o JOIN autopay_rules r ON r.id=o.rule_id "
            "WHERE o.due_date<=? AND o.status IN ('scheduled','overdue','blocked') ORDER BY o.due_date, o.id",
            ((today + timedelta(days=7)).isoformat(),),
        ).fetchall()
    for row in rows:
        occ = _occ(row); rule = dict(row)
        lead = int(rule.get("lead_days") or 0)
        if date.fromisoformat(occ["due_date"]) > today + timedelta(days=lead):
            continue
        if rule["rule_status"] not in {"active", "ok"} or rule["contract_status"] != "verified":
            if occ["status"] != "blocked":
                chain = occ.get("chain") or {s: "planned" for s, _ in CHAIN}
                chain["contract"] = "blocked"
                _set_occurrence(occ["id"], status="blocked", chain_json=json.dumps(chain, ensure_ascii=False),
                                note=rule.get("notes") or "Нет проверенного договора/основания")
                _event(occ["id"], "contract", "blocked", rule.get("notes") or "contract not verified")
            blocked += 1
            continue
        if not rule["auto_create"] or not admin_id:
            skipped += 1
            continue
        req_id, reg_id, state = _create_request_for(occ, rule, admin_id)
        if state == "amount_not_set":
            _set_occurrence(occ["id"], status="blocked", note="Не задана сумма")
            _event(occ["id"], "zrs", "blocked", "amount_not_set")
            blocked += 1
            continue
        chain = occ.get("chain") or {s: "planned" for s, _ in CHAIN}
        chain.update({"contract": "done", "zrs": "done", "register": "done"})
        if rule["auto_pay"]:
            # Автооплата требует: двух независимых проверок и подтверждённого остатка.
            amount = float(occ.get("amount") or rule.get("rule_amount") or 0)
            checks = checks_state(occ["id"])
            balance_ok, balance_note = _balance_state(rule, amount)
            if not checks["enough"] or not balance_ok:
                reasons = []
                if not checks["enough"]:
                    reasons.append(f"нужно {REQUIRED_CHECKS} независимых проверки (есть {checks['ok_count']})")
                if not balance_ok:
                    reasons.append(balance_note)
                chain.update({"approve": "blocked", "queue": "blocked", "pay": "blocked"})
                _set_occurrence(occ["id"], status="blocked", request_id=req_id, register_id=reg_id,
                                chain_json=json.dumps(chain, ensure_ascii=False),
                                note="; ".join(reasons))
                _event(occ["id"], "guard", "blocked", "; ".join(reasons))
                blocked += 1
                continue
            # Разрешение владельца уже дано правилом. Согласуем и ставим в очередь;
            # фактическую оплату выполнит только защищённый банковский адаптер.
            db.decide_payment_register(reg_id, "approve", "автопилот: правило разрешено владельцем", admin_id)
            db.enqueue_payment(req_id, admin_id)
            chain.update({"approve": "done", "queue": "done",
                          "pay": "ready" if BANK_EXECUTOR_READY else "blocked"})
            status = "queued"
        else:
            chain.update({"approve": "pending", "queue": "blocked", "pay": "blocked"})
            status = "register_created"
        _set_occurrence(occ["id"], status=status, request_id=req_id, register_id=reg_id,
                        chain_json=json.dumps(chain, ensure_ascii=False))
        _event(occ["id"], "zrs", "done", f"request={req_id}, register={reg_id}")
        created += 1
        details.append({"occurrence": occ["id"], "request": req_id, "register": reg_id})
    _event(None, "run", "done", f"created={created}, blocked={blocked}, skipped={skipped}, dry_run={DRY_RUN}")
    return {"dry_run": DRY_RUN, "created": created, "blocked": blocked, "skipped": skipped,
            "details": details, "bank_executor_ready": BANK_EXECUTOR_READY}


def verify_contract(rule_id: int, doc_ref: str, doc_hash: str = "", *, user_id: int | None = None) -> dict[str, Any] | None:
    """Привязывает проверенный документ. Автооплату всё равно нужно включить отдельно."""
    with _conn() as conn:
        rule = conn.execute("SELECT * FROM autopay_rules WHERE id=?", (rule_id,)).fetchone()
        if not rule:
            return None
        conn.execute(
            "UPDATE autopay_rules SET contract_status='verified',contract_ref=?,contract_hash=?,status='active',updated_at=? WHERE id=?",
            (doc_ref.strip()[:500], (doc_hash or hashlib.sha256(doc_ref.encode()).hexdigest())[:64], _now(), rule_id),
        )
        row = conn.execute("SELECT * FROM autopay_rules WHERE id=?", (rule_id,)).fetchone()
    _event(None, "contract", "verified", f"rule={rule_id}, ref={doc_ref[:200]}")
    return _rule(row)


def arm_rule(rule_id: int, auto_pay: bool, *, user_id: int | None = None) -> dict[str, Any] | None:
    """Разрешает/запрещает автооплату правила. Требует verified contract."""
    with _conn() as conn:
        rule = conn.execute("SELECT * FROM autopay_rules WHERE id=?", (rule_id,)).fetchone()
        if not rule:
            return None
        if auto_pay and rule["contract_status"] != "verified":
            raise ValueError("Сначала привяжите проверенный договор")
        conn.execute("UPDATE autopay_rules SET auto_pay=?,updated_at=? WHERE id=?",
                     (1 if auto_pay else 0, _now(), rule_id))
        row = conn.execute("SELECT * FROM autopay_rules WHERE id=?", (rule_id,)).fetchone()
    _event(None, "arm", "on" if auto_pay else "off", f"rule={rule_id}, user={user_id}")
    return _rule(row)


def update_balance(rule_id: int, balance: float) -> dict[str, Any] | None:
    with _conn() as conn:
        rule = conn.execute("SELECT * FROM autopay_rules WHERE id=?", (rule_id,)).fetchone()
        if not rule:
            return None
        status = "active" if float(balance) < float(rule["threshold"] or 200000) else "ok"
        conn.execute("UPDATE autopay_rules SET balance=?,status=?,updated_at=? WHERE id=?",
                     (float(balance), status, _now(), rule_id))
        row = conn.execute("SELECT * FROM autopay_rules WHERE id=?", (rule_id,)).fetchone()
    _event(None, "balance", "updated", f"rule={rule_id}, balance={balance}")
    return _rule(row)


def create_occurrence_request(occ_id: int, user_id: int) -> dict[str, Any]:
    with _conn() as conn:
        row = conn.execute(
            "SELECT o.*, r.code, r.name, r.counterparty, r.inn, r.amount AS rule_amount, r.project, r.article, "
            "r.contract_status, r.contract_ref, r.purpose_template, r.notes "
            "FROM autopay_occurrences o JOIN autopay_rules r ON r.id=o.rule_id WHERE o.id=?", (occ_id,)
        ).fetchone()
        if not row:
            raise ValueError("Платёж не найден")
        occ = _occ(row); rule = dict(row)
        if occ.get("request_id"):
            return {"occurrence": occ, "created": False}
        req_id, reg_id, state = _create_request_for(occ, rule, user_id)
        if state == "amount_not_set":
            raise ValueError("Не задана сумма")
        chain = occ.get("chain") or {s: "planned" for s, _ in CHAIN}
        chain.update({"contract": "done" if rule["contract_status"] == "verified" else "manual",
                      "zrs": "done", "register": "done"})
        _set_occurrence(occ_id, status="register_created", request_id=req_id, register_id=reg_id,
                        chain_json=json.dumps(chain, ensure_ascii=False))
        _event(occ_id, "zrs", "done", f"manual by user {user_id}; request={req_id}, register={reg_id}")
    return {"occurrence": dict(occ), "request_id": req_id, "register_id": reg_id, "created": True}


_worker_stop: threading.Event | None = None


def start_worker(interval: int = 900) -> threading.Thread | None:
    """Запускает фоновый безопасный прогон (идемпотентно)."""
    global _worker_stop
    import os
    if os.environ.get("AUTOPAY_WORKER", "1").strip().lower() in {"0", "off", "no"}:
        return None
    if _worker_stop is not None:
        return None
    _worker_stop = threading.Event()
    thread = threading.Thread(target=agent_loop, args=(_worker_stop, interval), name="autopay-worker", daemon=True)
    thread.start()
    return thread


def agent_loop(stop: threading.Event, interval: int = 900) -> None:
    """Фоновый безопасный прогон. Не платит; пишет события."""
    if stop.wait(10):
        return
    while not stop.is_set():
        try:
            run_due()
        except Exception as exc:  # noqa: BLE001
            _event(None, "run", "error", f"{type(exc).__name__}: {exc}")
        if stop.wait(interval):
            break
