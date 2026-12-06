"""Смены машинистов: ограниченный ввод часов и месячные черновики.

Водитель/машинист видит только свои смены. Никакие финансовые данные ему
не отдаются. ЭСМ-7, УПД и расчёт ЗП формируются как ЧЕРНОВИКИ: без подписи,
без отправки в ЭДО и без проводок.
"""
from __future__ import annotations

import json
from calendar import monthrange
from datetime import date, datetime, timezone
from typing import Any

from . import db

CUSTOMERS = [
    {"code": "PTS-R", "name": "ПТС-Р", "short": "ПТС-Р"},
    {"code": "BELGOROD", "name": "Белый город", "short": "Белый город"},
    {"code": "INTERNAL", "name": "ООО «Результат»", "short": "Внутренний"},
]

# ЦФО = машина. AUP — офис, без машины.
PROJECTS = [
    {"code": "0887", "name": "0887", "rate": 600, "short": "LIUGONG 0887", "customer": "PTS-R",
     "machine": "LIUGONG 0887", "kind": "machine"},
    {"code": "3758", "name": "3758", "rate": 600, "short": "LIUGONG 3758", "customer": "PTS-R",
     "machine": "LIUGONG 3758", "kind": "machine"},
    {"code": "8236", "name": "8236", "rate": 600, "short": "LIUGONG РСК 8236", "customer": "PTS-R",
     "machine": "LIUGONG РСК 8236", "kind": "machine"},
    {"code": "0610", "name": "0610", "rate": 750, "short": "JCB 0610", "customer": "PTS-R",
     "machine": "JCB 0610", "kind": "machine"},
    {"code": "0611", "name": "0611", "rate": 750, "short": "JCB 0611", "customer": "PTS-R",
     "machine": "JCB 0611", "kind": "machine"},
    {"code": "0445", "name": "0445", "short": "JCB 08 КК 0445", "customer": "PTS-R",
     "machine": "JCB 08 КК 0445", "kind": "machine"},
    {"code": "5462", "name": "5462", "short": "Bobcat S185 5462", "customer": "PTS-R",
     "machine": "Bobcat S185 5462", "kind": "machine"},
    {"code": "AUP", "name": "АУП (офис)", "short": "АУП · офис", "customer": "INTERNAL",
     "machine": "", "kind": "office"},
]

OBJECTS = [
    {"code": "BAIKAL", "name": "Байкальская 28", "short": "Байкальская",
     "address": "Москва, ул. Байкальская, 28/3", "kind": "machine"},
    {"code": "ANGARSK", "name": "Ангарская 25", "short": "Ангарская",
     "address": "Москва, ул. Ангарская, 25", "kind": "machine"},
    {"code": "GOLYAN", "name": "Гольяново", "short": "Гольяново",
     "address": "Москва, Гольяново", "kind": "machine"},
    {"code": "KASIM", "name": "Касимовская 31/2", "short": "Касимовская",
     "address": "Москва, ул. Касимовская, 31/2", "kind": "machine"},
    {"code": "OFFICE", "name": "Офис", "short": "Офис",
     "address": "Москва, 3-я Хорошёвская, 2с1", "kind": "office"},
]

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_schema() -> None:
    with db.db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS shifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                work_date TEXT NOT NULL,
                customer TEXT NOT NULL DEFAULT '',
                project TEXT NOT NULL,
                object TEXT NOT NULL,
                machine TEXT,
                rate REAL NOT NULL DEFAULT 0,
                amount REAL NOT NULL DEFAULT 0,
                hours REAL NOT NULL,
                description TEXT,
                status TEXT NOT NULL DEFAULT 'submitted',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                approved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
                approved_at TEXT,
                UNIQUE(user_id, work_date, project, object)
            );
            CREATE INDEX IF NOT EXISTS idx_shifts_user_date ON shifts(user_id, work_date);
            CREATE INDEX IF NOT EXISTS idx_shifts_date_status ON shifts(work_date, status);
            CREATE TABLE IF NOT EXISTS shift_closings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                month TEXT NOT NULL,
                customer TEXT NOT NULL,
                contract TEXT,
                rate REAL NOT NULL,
                vat_rate REAL NOT NULL DEFAULT 22,
                esm7_json TEXT NOT NULL,
                upd_json TEXT NOT NULL,
                payroll_json TEXT NOT NULL,
                created_by INTEGER,
                created_at TEXT NOT NULL
            );
            """
        )
        cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(shifts)").fetchall()}
        if "customer" not in cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN customer TEXT NOT NULL DEFAULT ''")
        if "rate" not in cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN rate REAL NOT NULL DEFAULT 0")
        if "amount" not in cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN amount REAL NOT NULL DEFAULT 0")
        if "day_hours" not in cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN day_hours REAL NOT NULL DEFAULT 0")
            conn.execute("UPDATE shifts SET day_hours=hours WHERE day_hours=0 AND hours>0")
        if "night_hours" not in cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN night_hours REAL NOT NULL DEFAULT 0")


def options() -> dict[str, list[dict[str, Any]]]:
    return {"customers": list(CUSTOMERS), "projects": list(PROJECTS),
            "objects": list(OBJECTS), "machines": []}


def _clean(value: Any, limit: int = 200) -> str:
    return str(value or "").strip()[:limit]


def create_shift(user_id: int, data: dict[str, Any]) -> dict[str, Any]:
    work_date = _clean(data.get("work_date"), 10)
    try:
        d = date.fromisoformat(work_date)
    except ValueError:
        raise ValueError("Неверная дата")
    if d > date.today():
        raise ValueError("Нельзя вносить будущую смену")
    if d < date.today().replace(year=date.today().year - 1):
        raise ValueError("Слишком старая дата")
    project_code = _clean(data.get("project"), 80)
    object_code = _clean(data.get("object"), 80)
    project = next((p for p in PROJECTS if p["code"] == project_code), None)
    obj = next((o for o in OBJECTS if o["code"] == object_code), None)
    if not project or not obj:
        raise ValueError("Выберите проект (ЦФО) и объект из списка")
    if project["kind"] != obj["kind"]:
        raise ValueError("Объект не относится к выбранному ЦФО")
    customer_code = _clean(data.get("customer"), 40)
    if customer_code:
        customer = next((c for c in CUSTOMERS if c["code"] == customer_code), None)
        if not customer:
            raise ValueError("Выберите заказчика из списка")
    else:
        customer = next((c for c in CUSTOMERS if c["code"] == project["customer"]), None)
    customer_name = customer["name"] if customer else "—"
    project_name = project["name"]
    object_name = obj["name"]
    machine_name = project.get("machine") or "—"
    rate = float(project.get("rate") or 0)
    with db.db() as conn:
        row = conn.execute("SELECT COALESCE(hourly_rate,0) AS r FROM users WHERE id=?", (user_id,)).fetchone()
    if row and float(row["r"] or 0) > 0:
        rate = float(row["r"])
    with db.db() as conn:
        row = conn.execute("SELECT COALESCE(hourly_rate,0) AS r FROM users WHERE id=?", (user_id,)).fetchone()
    if row and float(row["r"] or 0) > 0:
        rate = float(row["r"])  # личная ставка машиниста важнее ставки ЦФО
    raw_day = data.get("day_hours")
    raw_night = data.get("night_hours")
    if raw_day is not None or raw_night is not None:
        try:
            day_hours = float(raw_day or 0)
            night_hours = float(raw_night or 0)
        except (TypeError, ValueError):
            raise ValueError("Часы день/ночь — числа")
        if day_hours < 0 or night_hours < 0:
            raise ValueError("Часы не могут быть отрицательными")
        hours = day_hours + night_hours
    else:
        try:
            hours = float(data.get("hours"))
        except (TypeError, ValueError):
            raise ValueError("Часы — число")
        day_hours, night_hours = hours, 0.0
    if hours <= 0 or hours > 24:
        raise ValueError("Сумма часов должна быть от 0 до 24")
    description = _clean(data.get("description"), 1000)
    now = _now()
    with db.db() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO shifts(user_id,work_date,customer,project,object,machine,rate,amount,hours,day_hours,night_hours,description,status,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'submitted',?,?)",
                (user_id, d.isoformat(), customer_name, project_name, object_name, machine_name,
                 rate, round(hours * rate, 2), round(hours, 2), round(day_hours, 2), round(night_hours, 2), description, now, now),
            )
        except Exception as exc:
            if "UNIQUE" in str(exc):
                raise ValueError("За этот день по этому проекту/объекту уже есть смена")
            raise
        return dict(conn.execute("SELECT * FROM shifts WHERE id=?", (cur.lastrowid,)).fetchone())


def _can_edit(shift: dict[str, Any], user: dict[str, Any]) -> bool:
    if user.get("role") in {"owner", "accountant", "logist"}:
        return True
    return int(shift["user_id"]) == int(user["id"]) and shift["status"] in {"submitted", "rejected"}


def update_shift(shift_id: int, user: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    with db.db() as conn:
        row = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
        if not row:
            raise ValueError("Смена не найдена")
        shift = dict(row)
        if not _can_edit(shift, user):
            raise PermissionError("Нет прав на эту смену")
        fields: dict[str, Any] = {}
        if "hours" in data:
            hours = float(data["hours"])
            if hours <= 0 or hours > 24:
                raise ValueError("Часы должны быть от 0 до 24")
            fields["hours"] = round(hours, 2)
        for k in ("project", "object", "machine", "description"):
            if k in data:
                fields[k] = _clean(data[k], 1000 if k == "description" else 160)
        if not fields:
            return shift
        # петля качества: фиксируем правку человека (траектория для правил/примеров)
        for key in ("hours", "object", "project", "machine"):
            if key in fields and str(fields[key]) != str(shift.get(key)):
                db.log_correction("shifts", f"shift:{shift_id}", key, shift.get(key), fields[key], user["id"])
        fields["updated_at"] = _now()
        conn.execute(
            "UPDATE shifts SET " + ",".join(k + "=?" for k in fields) + " WHERE id=?",
            tuple(fields.values()) + (shift_id,),
        )
        return dict(conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone())


def delete_shift(shift_id: int, user: dict[str, Any]) -> None:
    with db.db() as conn:
        row = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
        if not row:
            raise ValueError("Смена не найдена")
        shift = dict(row)
        if not _can_edit(shift, user) or shift["status"] == "approved":
            raise PermissionError("Нельзя удалить")
        conn.execute("DELETE FROM shifts WHERE id=?", (shift_id,))


def list_shifts(user: dict[str, Any], month: str = "", status: str = "") -> list[dict[str, Any]]:
    where = ["1=1"]
    params: list[Any] = []
    if user.get("role") == "driver":
        where.append("s.user_id=?")
        params.append(user["id"])
    if month:
        where.append("substr(s.work_date,1,7)=?")
        params.append(month)
    if status in {"submitted", "approved", "rejected"}:
        where.append("s.status=?")
        params.append(status)
    sql = (
        "SELECT s.*, u.name AS driver_name, u.email AS driver_email "
        "FROM shifts s JOIN users u ON u.id=s.user_id WHERE " + " AND ".join(where) +
        " ORDER BY s.work_date DESC, s.id DESC LIMIT 1000"
    )
    with db.db() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def decide_shift(shift_id: int, decision: str, user: dict[str, Any]) -> dict[str, Any]:
    if decision not in {"approve", "reject"}:
        raise ValueError("Неверное решение")
    with db.db() as conn:
        row = conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()
        if not row:
            raise ValueError("Смена не найдена")
        conn.execute(
            "UPDATE shifts SET status=?,approved_by=?,approved_at=?,updated_at=? WHERE id=?",
            ("approved" if decision == "approve" else "rejected", user["id"], _now(), _now(), shift_id),
        )
        return dict(conn.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone())


def _month_bounds(month: str) -> tuple[str, str]:
    try:
        y, m = map(int, month.split("-"))
        start = date(y, m, 1)
        end = date(y, m, monthrange(y, m)[1])
    except Exception:
        raise ValueError("Месяц должен быть YYYY-MM")
    return start.isoformat(), end.isoformat()


def close_month(month: str, customer: str, contract: str, rate: float, vat_rate: float,
                base_salary: float, user_id: int) -> dict[str, Any]:
    start, end = _month_bounds(month)
    if rate <= 0:
        raise ValueError("Ставка должна быть > 0")
    with db.db() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT s.*, u.name AS driver_name FROM shifts s JOIN users u ON u.id=s.user_id "
            "WHERE s.status='approved' AND s.work_date BETWEEN ? AND ? ORDER BY s.work_date, s.id",
            (start, end),
        ).fetchall()]
    if not rows:
        raise ValueError("Нет утверждённых смен за месяц")
    esm_rows = []
    total_hours = 0.0
    total_amount = 0.0
    for s in rows:
        amount = round(float(s["hours"]) * float(rate), 2)
        total_hours += float(s["hours"])
        total_amount += amount
        esm_rows.append({
            "date": s["work_date"], "driver": s["driver_name"], "machine": s["machine"] or "",
            "project": s["project"], "object": s["object"], "hours": s["hours"],
            "rate": rate, "amount": amount,
        })
    vat = round(total_amount * float(vat_rate) / (100 + float(vat_rate)), 2)
    net = round(total_amount - vat, 2)
    upd = {
        "status": "ЧЕРНОВИК", "period": month, "customer": customer, "contract": contract,
        "amount_with_vat": round(total_amount, 2), "net": net, "vat": vat,
        "vat_rate": vat_rate, "note": "Не подписано, не отправлено в ЭДО.",
    }
    by_driver: dict[str, dict[str, Any]] = {}
    for s in rows:
        key = str(s["user_id"])
        gross = float(base_salary or 0)
        ndfl = round(gross * 0.13, 2)
        item = by_driver.setdefault(key, {
            "driver": s["driver_name"], "hours": 0.0, "base_salary": base_salary,
            "gross": round(gross, 2), "ndfl": ndfl, "net": round(gross - ndfl, 2),
            "insurance_ref": round(gross * 0.30, 2), "status": "ЧЕРНОВИК",
        })
        item["hours"] = round(item["hours"] + float(s["hours"]), 2)
    payroll = {
        "status": "ЧЕРНОВИК", "period": month, "base_salary": base_salary,
        "rows": sorted(by_driver.values(), key=lambda x: x["driver"]),
        "note": "Начисление не создано. Нужны утверждённая ведомость, НДФЛ/взносы и проверка.",
    }
    esm = {
        "status": "ЧЕРНОВИК", "form": "ЭСМ-7", "period": month, "customer": customer,
        "contract": contract, "rows": esm_rows, "total_hours": round(total_hours, 2),
        "total_amount": round(total_amount, 2), "note": "Печатная форма-черновик, без подписи.",
    }
    with db.db() as conn:
        cur = conn.execute(
            "INSERT INTO shift_closings(month,customer,contract,rate,vat_rate,esm7_json,upd_json,payroll_json,created_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (month, customer, contract, rate, vat_rate,
             json.dumps(esm, ensure_ascii=False), json.dumps(upd, ensure_ascii=False),
             json.dumps(payroll, ensure_ascii=False), user_id, _now()),
        )
        closing_id = int(cur.lastrowid)
    return {"id": closing_id, "esm7": esm, "upd": upd, "payroll": payroll}

def bulk_month(user: dict[str, Any], month: str, customer_code: str, project_code: str, object_code: str,
               machine_code: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Массово вносит часы за месяц. 0/пусто — пропуск; approved не меняем."""
    if user.get("role") not in {"driver", "owner", "accountant", "logist"}:
        raise PermissionError("Нет доступа")
    start_s, end_s = _month_bounds(month)
    start = date.fromisoformat(start_s)
    end = date.fromisoformat(end_s)
    project = next((p for p in PROJECTS if p["code"] == project_code), None)
    obj = next((o for o in OBJECTS if o["code"] == object_code), None)
    if not project or not obj:
        raise ValueError("Выберите проект (ЦФО) и объект")
    if project["kind"] != obj["kind"]:
        raise ValueError("Объект не относится к выбранному ЦФО")
    if customer_code:
        customer = next((c for c in CUSTOMERS if c["code"] == customer_code), None)
        if not customer:
            raise ValueError("Выберите заказчика из списка")
    else:
        customer = next((c for c in CUSTOMERS if c["code"] == project["customer"]), None)
    customer_name = customer["name"] if customer else "—"
    project_name = project["name"]
    machine_name = project.get("machine") or "—"
    rate = float(project.get("rate") or 0)
    created = updated = skipped = 0
    errors: list[dict[str, Any]] = []
    now = _now()
    with db.db() as conn:
        for row in rows:
            try:
                d = date.fromisoformat(str(row.get("work_date", "")))
                if row.get("day_hours") is not None or row.get("night_hours") is not None:
                    day_hours = float(row.get("day_hours") or 0)
                    night_hours = float(row.get("night_hours") or 0)
                    hours = day_hours + night_hours
                else:
                    hours = float(row.get("hours") or 0)
                    day_hours, night_hours = hours, 0.0
            except (ValueError, TypeError):
                errors.append({"date": row.get("work_date"), "error": "Неверная дата/часы"})
                continue
            if day_hours < 0 or night_hours < 0:
                errors.append({"date": d.isoformat(), "error": "Отрицательные часы"})
                continue
            if d < start or d > end:
                errors.append({"date": d.isoformat(), "error": "Дата вне месяца"})
                continue
            if d > date.today():
                errors.append({"date": d.isoformat(), "error": "Будущая дата"})
                continue
            if hours <= 0:
                continue
            if hours > 24:
                errors.append({"date": d.isoformat(), "error": "Часы > 24"})
                continue
            existing = conn.execute(
                "SELECT * FROM shifts WHERE user_id=? AND work_date=? AND project=? AND object=?",
                (user["id"], d.isoformat(), project["name"], obj["name"]),
            ).fetchone()
            if existing:
                if existing["status"] == "approved":
                    skipped += 1
                    continue
                conn.execute(
                    "UPDATE shifts SET customer=?,machine=?,rate=?,amount=?,hours=?,day_hours=?,night_hours=?,description=?,status='submitted',updated_at=? WHERE id=?",
                    (customer_name, machine_name, rate, round(hours * rate, 2), round(hours, 2), round(day_hours, 2), round(night_hours, 2), _clean(row.get("description"), 1000), now, existing["id"]),
                )
                updated += 1
            else:
                conn.execute(
                    "INSERT INTO shifts(user_id,work_date,customer,project,object,machine,rate,amount,hours,day_hours,night_hours,description,status,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'submitted',?,?)",
                    (user["id"], d.isoformat(), customer_name, project_name, obj["name"], machine_name,
                     rate, round(hours * rate, 2), round(hours, 2), round(day_hours, 2), round(night_hours, 2), _clean(row.get("description"), 1000), now, now),
                )
                created += 1
    return {"created": created, "updated": updated, "skipped": skipped, "errors": errors,
            "month": month, "customer": customer_name, "project": project["name"],
            "object": obj["name"], "machine": machine_name}
