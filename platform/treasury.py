"""Казначейство: заявки на оплату и автоматическая сверка с выпиской банка.

Банковские операции читаются из data/live/bank_operations.json (collector
kontur_bank.py). Сопоставление — по сумме + контрагенту/номеру счёта/проекту.
Ничего не отправляет в банк.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import config, db


def load_bank_operations() -> dict[str, Any]:
    path = config.DATA_DIR / "bank_operations.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def bank_summary() -> dict[str, Any]:
    data = load_bank_operations()
    return {
        "synced_at": data.get("synced_at"),
        "period": data.get("period"),
        "count": data.get("count", 0),
        "outgoing_count": data.get("outgoing_count", 0),
        "outgoing_sum": data.get("outgoing_sum", 0),
        "source": data.get("source", "evrika.bank"),
    }


def _norm(value: Any) -> str:
    text = str(value or "").upper().replace("Ё", "Е")
    text = re.sub(r"[«»\"'`]", " ", text)
    text = re.sub(r"\b(ООО|ОАО|ЗАО|ПАО|АО|ИП|ГК|ТД|ОГРН|ИНН|КПП)\b", " ", text)
    text = re.sub(r"[^A-ZА-Я0-9]+", " ", text)
    return " ".join(text.split())


def _tokens(value: Any) -> set[str]:
    return {t for t in _norm(value).split() if len(t) >= 3}


def counterparty_match(a: Any, b: Any) -> bool:
    """Совместимость: точное совпадение или сильное пересечение токенов."""
    return counterparty_score(a, b) >= 2


def counterparty_score(a: Any, b: Any) -> int:
    """3 — точное имя, 2 — сильное совпадение, 1 — слабое, 0 — нет."""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0
    if na == nb:
        return 3
    ta, tb = _tokens(na), _tokens(nb)
    if not ta or not tb:
        return 0
    common = ta & tb
    if not common:
        return 0
    coverage = len(common) / max(len(ta), len(tb))
    if len(common) >= 2 and coverage >= 0.6:
        return 2
    if len(common) >= 1 and min(len(ta), len(tb)) == 1 and max(len(ta), len(tb)) <= 3:
        return 1
    return 0


def _invoice_key(value: Any) -> str:
    return re.sub(r"[^0-9A-ZА-Я]", "", str(value or "").upper().replace("Ё", "Е"))


def _invoice_in(value: Any, text: Any) -> bool:
    key = _invoice_key(value)
    if len(key) < 3:
        return False
    hay = _invoice_key(text)
    return key in hay


def _date_key(value: Any) -> str:
    if not value:
        return ""
    return str(value)[:10]


def operation_matches_request(op: dict[str, Any], req: dict[str, Any]) -> tuple[bool, int]:
    if op.get("direction") != "out":
        return False, 0
    try:
        amount = float(op.get("outcome") or 0)
    except (TypeError, ValueError):
        return False, 0
    try:
        req_amount = float(req.get("amount") or 0)
    except (TypeError, ValueError):
        return False, 0
    if req_amount <= 0 or abs(amount - req_amount) > 0.011:
        return False, 0

    req_date = _date_key(req.get("request_date"))
    op_date = _date_key(op.get("date"))
    if req_date and op_date and op_date < req_date:
        return False, 0

    score = counterparty_score(op.get("counterparty"), req.get("counterparty"))
    purpose_text = (op.get("purpose") or "") + " " + str(op.get("number") or "")
    req_inn = re.sub(r"\D", "", str(req.get("inn") or ""))
    if len(req_inn) >= 10 and req_inn in purpose_text:
        score += 2
    if _invoice_in(req.get("invoice_number"), purpose_text):
        score += 3
    project = _norm(req.get("project"))
    if project and len(project) >= 4 and project in _norm(op.get("purpose")):
        score += 1
    purpose_tokens = _tokens(req.get("purpose"))
    if purpose_tokens:
        common = purpose_tokens & _tokens(op.get("purpose"))
        if len(common) >= 2:
            score += 1
    return score >= 3, score


def match_requests(
    requests: Iterable[dict[str, Any]],
    operations: Iterable[dict[str, Any]],
    used_bank_ids: set[str] | None = None,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    used = set(used_bank_ids or set())
    result: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for req in sorted(requests, key=lambda r: (_date_key(r.get("due_date")) or _date_key(r.get("request_date")), r.get("id") or 0)):
        best = None
        best_score = 0
        for op in operations:
            if not op.get("id") or op["id"] in used:
                continue
            ok, score = operation_matches_request(op, req)
            if not ok:
                continue
            if best is None or score > best_score or (
                score == best_score and _date_key(op.get("date")) < _date_key(best.get("date"))
            ):
                best, best_score = op, score
        if best is not None:
            used.add(best["id"])
            result.append((req, best))
    return result


def sync_matches() -> list[dict[str, Any]]:
    data = load_bank_operations()
    operations = data.get("items") or []
    if not operations:
        return []
    pending = db.list_payment_requests("pending")
    matches = match_requests(pending, operations, db.used_bank_doc_ids())
    out: list[dict[str, Any]] = []
    for req, op in matches:
        paid = db.set_payment_status(
            int(req["id"]), "paid",
            paid_at=_date_key(op.get("date")) or datetime.now(timezone.utc).date().isoformat(),
            paid_amount=float(op.get("outcome") or 0),
            paid_bank_doc_id=op.get("id"),
            bank_number=str(op.get("number") or ""),
        )
        if paid:
            out.append({
                "id": req["id"],
                "number": req.get("number"),
                "counterparty": req.get("counterparty"),
                "amount": req.get("amount"),
                "bank_number": op.get("number"),
                "bank_date": op.get("date"),
            })
    return out


def request_stats(items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    today = date.today().isoformat()
    items = list(items)
    pending = [x for x in items if x.get("status") == "pending"]
    paid = [x for x in items if x.get("status") == "paid"]
    rejected = [x for x in items if x.get("status") == "rejected"]
    overdue = [x for x in pending if x.get("due_date") and str(x["due_date"])[:10] < today]
    return {
        "pending_count": len(pending),
        "pending_sum": round(sum(float(x.get("amount") or 0) for x in pending), 2),
        "paid_count": len(paid),
        "paid_sum": round(sum(float(x.get("paid_amount") or x.get("amount") or 0) for x in paid), 2),
        "rejected_count": len(rejected),
        "overdue_count": len(overdue),
        "overdue_sum": round(sum(float(x.get("amount") or 0) for x in overdue), 2),
    }


def payment_totals(items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Предварительная экономика ЗРС: к оплате сейчас / отсрочка / просрочено.

    «К оплате сейчас» — заявки к оплате без срока или со сроком на сегодня и
    раньше (включая просроченные). «Отсрочка» — срок в будущем. «Просрочено» —
    отдельный срез внутри «к оплате сейчас», чтобы подсветить риск.
    """
    today = date.today().isoformat()
    pending = [x for x in items if x.get("status") == "pending"]

    def bucket(rows: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "count": len(rows),
            "sum": round(sum(float(x.get("amount") or 0) for x in rows), 2),
        }

    def due(x: dict[str, Any]) -> str:
        return str(x.get("due_date") or "")[:10]

    now_rows = [x for x in pending if not due(x) or due(x) <= today]
    deferred_rows = [x for x in pending if due(x) and due(x) > today]
    overdue_rows = [x for x in pending if due(x) and due(x) < today]
    return {
        "now": bucket(now_rows),
        "deferred": bucket(deferred_rows),
        "overdue": bucket(overdue_rows),
        "pending": bucket(pending),
    }


def selected_totals(items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Итог по отмеченным галочками заявкам (только «к оплате»)."""
    selected = [x for x in items if x.get("status") == "pending" and x.get("selected")]
    return {
        "count": len(selected),
        "sum": round(sum(float(x.get("amount") or 0) for x in selected), 2),
    }
