"""Сборка снимка для API: live-ОСВ + контекст сервисов + сравнение с аудитом."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import config

AUDIT_PATH = config.AUDIT_PATH


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def num(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def num_or(mapping: dict[str, Any], key: str, default: float) -> float:
    value = mapping.get(key)
    return default if value is None else num(value)


def _turnover(accounts: dict[str, Any], number: str, side: str) -> float:
    return num((accounts.get(number) or {}).get("turnover_" + side))


def _balance(accounts: dict[str, Any], number: str) -> float:
    a = accounts.get(number) or {}
    return num(a.get("outgoing_debit")) - num(a.get("outgoing_credit"))


def _dds_category(purpose: str, direction: str) -> str:
    p = (purpose or "").upper().replace("Ё", "Е")
    # В назначениях почти всегда есть «НДС не облагается» — это не налоговый платёж.
    for phrase in ("НДС НЕ ОБЛАГАЕТСЯ", "НДС НЕ ОБЛАГ.", "БЕЗ НДС", "НДС НЕ ОБЛАГ"):
        p = p.replace(phrase, " ")
    p = re.sub(r"В\s*ТОМ\s*ЧИСЛЕ\s*НДС[^,.;]*", " ", p)
    p = re.sub(r"В\s*Т\.?\s*Ч\.?\s*НДС[^,.;]*", " ", p)
    p = re.sub(r"НДС\s*\d+\s*[%,]?", " ", p)
    if direction == "in":
        if "ЗАЙМ" in p or "ПОПОЛН" in p:
            return "Займы и пополнения"
        if "ПОСТАВ" in p or "ПОКУП" in p or "ОПЛАТ" in p or "ВЫРУЧ" in p:
            return "Покупатели"
        return "Прочие поступления"
    if any(x in p for x in ("НАЛОГ", "НДС", "НДФЛ", "ЕНП", "ВЗНОС", "ФНС", "СФР", "ПЕНИ", "ШТРАФ")):
        return "Налоги и взносы"
    if any(x in p for x in ("ЗАРПЛАТ", "АВАНС", "ОПЛАТА ТРУДА", "ОТПУСК", "БОЛЬНИЧ", "УДЕРЖ")):
        return "Зарплата"
    if any(x in p for x in ("ЛИЗИНГ", "ЕВРОПЛАН", "АРЕНД")):
        return "Лизинг и аренда"
    if any(x in p for x in ("ГСМ", "ТОПЛИВ", "АЗС", "БЕНЗИН", "ДИЗЕЛЬ")):
        return "Топливо"
    if any(x in p for x in ("КОМИССИ", "ОБСЛУЖИВАН", "БАНК")):
        return "Банковские услуги"
    if any(x in p for x in ("ПОСТАВ", "СЧЕТ", "СЧЁТ", "ТОВАР", "МАТЕРИАЛ", "ДОГОВОР")):
        return "Поставщики и подрядчики"
    if any(x in p for x in ("ЗАЙМ", "ПЕРЕВОД", "ПОПОЛН")):
        return "Займы и переводы"
    return "Прочие платежи"


# ---------- деньги: два остатка (учёт vs банк) и свежесть источников ----------
STALE_HOURS = 24  # порог из ТЗ: источник старше 24 ч = «данные устарели»
MSK = timezone(timedelta(hours=3))


def parse_ts(value: Any) -> datetime | None:
    """Дата/время из ISO-строки (или только даты) → aware UTC. None, если не разобрать."""
    if value is None or value == "":
        return None
    text = str(value).strip()
    try:
        if len(text) == 10:  # только дата ГГГГ-ММ-ДД
            return datetime.fromisoformat(text).replace(tzinfo=MSK).astimezone(timezone.utc)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def age_hours(value: Any, now: datetime | None = None) -> float | None:
    dt = parse_ts(value)
    if dt is None:
        return None
    now = now or datetime.now(timezone.utc)
    return round((now - dt).total_seconds() / 3600.0, 1)


def is_today(value: Any, now: datetime) -> bool:
    stamp = parse_ts(value)
    return bool(stamp and stamp <= now and stamp.astimezone(MSK).date() == now.astimezone(MSK).date())


def age_text(hours: float | None) -> str:
    if hours is None:
        return "нет данных"
    if hours < 24:
        return f"{int(round(hours))} ч"
    return f"{int(hours // 24)} дн."


def fmt_date(value: Any) -> str:
    dt = parse_ts(value)
    if dt is None:
        return "—"
    return dt.astimezone(MSK).strftime("%d.%m.%Y")


def fmt_datetime(value: Any) -> str:
    dt = parse_ts(value)
    if dt is None:
        return "—"
    return dt.astimezone(MSK).strftime("%d.%m.%Y %H:%M")


def rub_text(value: Any) -> str:
    try:
        amount = float(value or 0)
    except (TypeError, ValueError):
        amount = 0.0
    text = f"{amount:,.2f}".replace(",", "\u00a0").replace(".", ",")
    return f"{text}\u00a0₽"


def direct_balances(report: dict, now: datetime) -> dict:
    accounts = []
    for key, title in (("alfa", "Альфа-Банк"), ("vtb", "ВТБ")):
        row = (report.get("banks") or {}).get(key) or {}
        ts = parse_ts(row.get("as_of"))
        fresh = ts and 0 <= (now - ts).total_seconds() <= 1800
        confirmed = row.get("amount") is not None and bool(fresh)
        status = row.get("status") or "Ожидается первый ответ банка"
        if row.get("amount") is not None and not fresh:
            status = "Истёк срок актуальности банковского остатка"
        accounts.append(dict(bank=title, amount=row.get("amount") if confirmed else None,
                             confirmed=confirmed, as_of=row.get("as_of"), checked_at=row.get("checked_at"),
                             source=row.get("source"), status=status))
    complete = all(a["confirmed"] for a in accounts)
    return dict(known=complete, amount=round(sum(a["amount"] for a in accounts), 2) if complete else None,
                accounts=accounts, stale=not complete, as_of=min(a["as_of"] for a in accounts) if complete else None,
                source="Прямое обновление из банков", error="" if complete else "Ожидается подтверждение обоих банков",
                age_text="", note="", unconfirmed_total=0)


def _bank_balance(cash_actual: dict[str, Any], context: dict[str, Any],
                  now: datetime) -> dict[str, Any]:
    """Последний известный остаток банка.

    Приоритет — cash_actual.json (подтверждённый остаток из выписки).
    Старый остаток НЕ скрываем: показываем с датой и пометкой «устарел».
    Если выписки нет вовсе — known=False и честное «нет данных».
    """
    result: dict[str, Any] = {
        "known": False, "amount": None, "as_of": None, "source": "",
        "note": "", "accounts": [], "unconfirmed_total": 0.0, "stale": False,
        "stale_days": None, "age_hours": None, "age_text": "нет данных", "error": "",
    }
    if cash_actual and cash_actual.get("as_of") is not None:
        alfa = num(cash_actual.get("alfa"))
        vtb = num(cash_actual.get("vtb"))
        total = num(cash_actual.get("total"))
        as_of = str(cash_actual.get("as_of"))
        accounts = []
        if "alfa" in cash_actual:
            accounts.append({"bank": "АО «АЛЬФА-БАНК»", "amount": round(alfa, 2),
                             "as_of": cash_actual.get("alfa_as_of") or as_of,
                             "confirmed": cash_actual.get("alfa_confirmed", True) is True})
        if "vtb" in cash_actual:
            accounts.append({"bank": "Банк ВТБ (ПАО)", "amount": round(vtb, 2),
                             "as_of": cash_actual.get("vtb_as_of") or as_of,
                             "confirmed": cash_actual.get("vtb_confirmed", False) is True})
        unconfirmed = round(sum(a["amount"] for a in accounts if not a["confirmed"]), 2)
        confirmed = [a for a in accounts if a["confirmed"]]
        if accounts:
            total = sum(a["amount"] for a in confirmed)
        complete = all(a["confirmed"] and is_today(a["as_of"], now) for a in accounts)
        hours = age_hours(as_of, now)
        result.update({
            "known": bool(confirmed) if accounts else cash_actual.get("total") is not None, "amount": round(total, 2), "as_of": as_of,
            "source": str(cash_actual.get("source") or "Выписка банка (cash_actual.json)"),
            "note": str(cash_actual.get("note") or ""),
            "accounts": accounts,
            "unconfirmed_total": unconfirmed,
            "stale": not is_today(as_of, now) or not complete,
            "stale_days": int(hours // 24) if hours is not None else None,
            "age_hours": hours, "age_text": age_text(hours),
        })
        if result["stale"]:
            result["error"] = (f"Остаток банка на {fmt_date(as_of)} — возраст {result['age_text']}; "
                               "нужна свежая выписка")
        else:
            result["error"] = ""
        return result

    # Резерв: остаток из context.json (Контур), только интегрированные счета с остатком.
    found = []
    for item in ((context.get("bank") or {}).get("accounts") or []):
        balance = num(item.get("balance"))
        if item.get("integrated") and item.get("balance") is not None and item.get("last_sync"):
            found.append({
                "bank": str(item.get("bank") or ""),
                "amount": round(balance, 2),
                "as_of": str(item.get("last_sync")),
            })
    if found:
        as_of = max(x["as_of"] for x in found)
        hours = age_hours(as_of, now)
        result.update({
            "known": True,
            "amount": round(sum(x["amount"] for x in found), 2),
            "as_of": as_of,
            "source": "Контур (context.json, остаток счёта)",
            "accounts": found,
            "stale": not all(is_today(x["as_of"], now) for x in found),
            "stale_days": int(hours // 24) if hours is not None else None,
            "age_hours": hours, "age_text": age_text(hours),
            "error": f"Остаток банка на {fmt_date(as_of)} — возраст {age_text(hours)}",
        })
        if not result["stale"]:
            result["error"] = ""
        return result

    result["error"] = "Нет подтверждённого остатка банка: нет cash_actual.json и выписки"
    return result


def _money_block(cash_osv: float, osv: dict[str, Any], bank: dict[str, Any]) -> dict[str, Any]:
    """Два остатка: «по учёту (ОСВ 51)» и «по банку (последняя выписка)» + расхождение."""
    accounting_known = bool(osv) and "51" in (osv.get("accounts") or {})
    accounting = {
        "label": "По учёту (ОСВ, счёт 51)",
        "amount": round(cash_osv, 2),
        "known": accounting_known,
        "source": "ОСВ · счёт 51",
        "as_of": osv.get("synced_at"),
        "period": osv.get("period"),
    }
    bank_block = dict(bank)
    bank_block["label"] = "По данным банков"
    diff = None
    diff_text = ""
    if accounting_known and bank.get("known") and not bank.get("stale"):
        diff = round(cash_osv - num(bank.get("amount")), 2)
        if abs(diff) <= 1:
            diff_text = "Остатки совпадают (расхождение ≤ 1 ₽)."
        elif diff > 0:
            diff_text = (f"По учёту больше, чем в банке, на {rub_text(diff)} — "
                         "это платежи/операции, не проведённые в учёте на дату банка.")
        else:
            diff_text = (f"По банку больше, чем в учёте, на {rub_text(abs(diff))} — "
                         "в учёте не отражены поступления.")
    elif accounting_known and bank.get("stale"):
        diff_text = "Для сверки нужны подтверждённые остатки всех банков на дату ОСВ."
    elif not bank.get("known"):
        diff_text = "Расхождение не считается: нет подтверждённого остатка банка."
    else:
        diff_text = "Расхождение не считается: нет остатка по ОСВ, счёт 51."
    return {
        "accounting": accounting,
        "bank": bank_block,
        "diff": diff,
        "diff_text": diff_text,
        "as_of": {
            "accounting": osv.get("synced_at"),
            "bank": bank.get("as_of"),
        },
    }


def source_context(context, osv, ens, bank, now, exchange=None):
    """Use dated evidence from each service; the static inventory supplies labels."""
    sections = read_json(config.DATA_DIR / "evrika-sections.json", {}) or {}
    checks = sections.get("service_readings") or {}
    period = osv.get("period")
    through = osv.get("report_through") or ((period.get("to") or period.get("end")) if isinstance(period, dict) else None)
    sources = []
    for original in context.get("sources", []):
        src = dict(original)
        key = src.get("id")
        checked = as_of = src.get("last_sync")
        reason = "Последнее подтверждение из реестра подключений"
        valid = src.get("status") == "live"
        failed = src.get("status") == "missing"
        if key == "evrika":
            checked, as_of = osv.get("synced_at"), through
            valid = bool(osv.get("accounts")) and bool(as_of)
            reason = "ОСВ, конец периода " + fmt_date(as_of)
        elif key == "extern":
            readings = [x.get("synced_at") for x in (ens,) if x.get("inn") == config.COMPANY_INN
                        and (x.get("items") or x.get("balance") is not None) and parse_ts(x.get("synced_at"))]
            checked = as_of = max(readings, key=parse_ts, default=None)
            valid = bool(checked)
            reason = "Получен ответ кабинета организации" if valid else "Датированный ответ кабинета не получен"
        elif key == "ens":
            checked, as_of = ens.get("synced_at"), ens.get("as_of")
            valid = ens.get("inn") == config.COMPANY_INN and ens.get("balance") is not None and bool(as_of)
            reason = "Сальдо по данным ФНС на " + fmt_date(as_of)
        elif key in ("bank", "vtb"):
            record = ((exchange or {}).get("banks") or {}).get("alfa" if key == "bank" else "vtb") or {}
            src["name"] = ("Альфа-Банк" if key == "bank" else "ВТБ") + " · обмен с Контуром"
            checked, as_of = (exchange or {}).get("checked_at"), record.get("last_sync")
            valid = record.get("enabled") is True and not record.get("problem") and bool(as_of)
            failed = bool(record) and not valid
            reason = ("Обмен включён, обновление " + fmt_datetime(as_of) if valid else
                      "Обмен выключен" if record.get("enabled") is False else "Нет подтверждения обмена")
        elif key in checks:
            check = checks[key]
            checked = check.get("checked_at")
            valid = check.get("ok") is True
            if valid:
                as_of = checked
            reason = check["label"] if valid else "При проверке данные кабинета не получены"
        current = valid and is_today(checked, now) and is_today(as_of, now)
        src.update(status="live" if current else "missing" if failed else "partial", last_sync=checked,
                   data_as_of=as_of, detail=reason)
        sources.append(src)
    return dict(context, sources=sources, nds=checks.get("ndsplus", {}))


def _freshness(osv: dict[str, Any], context: dict[str, Any],
               bank_ops: dict[str, Any], cash_actual: dict[str, Any],
               now: datetime, documents: dict[str, Any] | None = None,
               details: dict[str, Any] | None = None) -> dict[str, Any]:
    """Свежесть источников: проверяем календарную дату в Москве."""
    items: list[dict[str, Any]] = []

    def add(sid: str, label: str, synced_at: Any, content_as_of: Any, note: str = "", require_content: bool = False) -> None:
        synced_dt = parse_ts(synced_at)
        content_dt = parse_ts(content_as_of)
        stamps = [dt for dt in (synced_dt, content_dt) if dt is not None]
        effective = min(stamps) if stamps else None
        hours = round((now - effective).total_seconds() / 3600.0, 1) if effective else None
        items.append({
            "id": sid,
            "label": label,
            "synced_at": str(synced_at) if synced_at else None,
            "content_as_of": str(content_as_of) if content_as_of else None,
            "effective_at": effective.isoformat(timespec="minutes") if effective else None,
            "effective_text": fmt_datetime(effective) if effective else "нет данных",
            "age_hours": hours,
            "age_text": age_text(hours),
            "known": hours is not None,
            "stale": not is_today(synced_at, now) or ((require_content or content_as_of is not None) and not is_today(content_as_of, now)),
            "note": note,
        })

    period = osv.get("period")
    through = osv.get("report_through")
    if not through and isinstance(period, dict):
        through = period.get("end") or period.get("to") or period.get("date_to")
    add("osv", "ОСВ (Контур.Эврика)", osv.get("synced_at"), through,
        "Проверяются дата получения и последний день отчёта.", require_content=True)
    for key, title in (("creditors", "Поставщики и авансы · 60"), ("debtors", "Покупатели · 62 Дт"), ("credit_62", "Покупатели · 62 Кт")):
        detail = (details or {}).get("debtors" if key == "credit_62" else key) or {}
        add(key, title, detail.get("synced_at"), detail.get("report_through") or detail.get("as_of"),
            "Расшифровка по контрагентам.", require_content=True)
        number = "60" if key == "creditors" else "62"
        row = (osv.get("accounts") or {}).get(number) or {}
        if key == "creditors":
            pairs = [(detail.get("debit_balance"), row.get("outgoing_debit")),
                     (detail.get("credit_balance"), row.get("outgoing_credit"))]
        elif key == "credit_62":
            credits = detail.get("credit_items")
            total = sum(num(x["credit"]) for x in credits) if isinstance(credits, list) and all(
                isinstance(x, dict) and type(x.get("credit")) in (int, float) for x in credits) else None
            pairs = [(total, row.get("outgoing_credit"))]
        else:
            rows = detail.get("items")
            total = sum(num(x["debit"]) for x in rows) if isinstance(rows, list) and all(
                isinstance(x, dict) and type(x.get("debit")) in (float, int) for x in rows) else None
            pairs = [(total, row.get("outgoing_debit"))]
        try:
            agrees = all(left is not None and right is not None
                         and round(float(left), 2) == round(float(right), 2) for left, right in pairs)
        except (TypeError, ValueError, OverflowError):
            agrees = False
        if not agrees or items[0]["stale"]:
            items[-1]["stale"] = True
            items[-1]["note"] += " Сверка с ОСВ за сегодня не подтверждена."
    ctx_sources = context.get("sources") or []
    # The directory lists services. Each mutable source has its own check below.
    for src in ctx_sources:
        add("context_" + str(src.get("id") or src.get("name")), str(src.get("name") or "Сервис Контура"),
            src.get("last_sync"), src.get("data_as_of"), src.get("detail", ""))
        if src.get("status") != "live":
            items[-1]["stale"] = True
    add("documents", "Архив документов", (documents or {}).get("synced_at"), None)
    ops = bank_ops.get("items") or []
    last_op = max((str(op.get("date"))[:10] for op in ops if op.get("date")), default=None)
    add("bank_operations", "Журнал операций Эврики", bank_ops.get("synced_at"), (bank_ops.get("period") or {}).get("to", "")[:10],
        "Последняя операция " + str(last_op or "не получена") + ". Проверен период журнала Эврики.", require_content=True)
    add("cash_actual", "Остаток банка (выписка)", cash_actual.get("as_of"), cash_actual.get("as_of"))

    for key, label in (("alfa", "Альфа-Банк"), ("vtb", "ВТБ")):
        if key in cash_actual:
            confirmed = cash_actual.get(key + "_confirmed", key == "alfa") is True
            add("balance_" + key, label, cash_actual.get(key + "_as_of") or cash_actual.get("as_of"),
                (cash_actual.get(key + "_as_of") or cash_actual.get("as_of")) if confirmed else None,
                require_content=True)

    stale = [x for x in items if x["stale"]]
    oldest = max(stale, key=lambda x: x["age_hours"] or 0) if stale else None
    banner = ""
    if stale:
        labels = ", ".join(x["label"] for x in stale)
        banner = f"Нет подтверждения за {fmt_date(now)}: {labels}."
    return {
        "checked_at": now.astimezone(MSK).isoformat(timespec="seconds"),
        "threshold_hours": STALE_HOURS,
        "stale": bool(stale),
        "banner": banner,
        "oldest_at": oldest["effective_at"] if oldest else None,
        "oldest_label": oldest["label"] if oldest else None,
        "max_age_text": age_text(oldest["age_hours"]) if oldest else "до 24 ч",
        "sources": items,
        "stale_sources": [
            {"id": x["id"], "label": x["label"], "age_text": x["age_text"],
             "effective_text": x["effective_text"]}
            for x in stale
        ],
    }


def build_reports(*, accounts: dict[str, Any], metrics: dict[str, Any],
                  bank_ops: dict[str, Any], creditors: dict[str, Any],
                  loans: dict[str, Any]) -> dict[str, Any]:
    """Черновые управленческие отчёты из ОСВ и банковской выписки."""
    revenue = num(metrics.get("revenue_net"))
    vat = num(metrics.get("revenue_vat"))
    cost = _turnover(accounts, "90.02", "debit")
    e26 = _turnover(accounts, "26", "debit")
    e25 = _turnover(accounts, "25", "debit")
    e44 = _turnover(accounts, "44", "debit")
    gross = revenue - cost
    opex = e26 + e25 + e44
    operating = gross - opex
    profit = num(metrics.get("profit_99"))
    pnl_warn = ["Черновик: не является бухгалтерской отчётностью."]
    if "90.02" not in accounts:
        pnl_warn.append("Нет счёта 90.02 — себестоимость не рассчитана.")
    if abs(profit - operating) > 1:
        pnl_warn.append(f"Прибыль 99 ({profit:,.2f}) не совпадает с расчётом ({operating:,.2f}) на {profit - operating:,.2f} ₽: счета 26/25/44/90 могут быть не закрыты.")
    pnl = {
        "lines": [
            {"label": "Выручка без НДС", "amount": revenue, "source": "90.01 – 90.03"},
            {"label": "НДС в выручке (справочно)", "amount": vat, "source": "90.03"},
            {"label": "Себестоимость продаж", "amount": cost, "source": "90.02"},
            {"label": "Валовая прибыль", "amount": gross, "source": "расчёт", "bold": True},
            {"label": "Управленческие расходы", "amount": e26, "source": "26"},
            {"label": "Общепроизводственные расходы", "amount": e25, "source": "25"},
            {"label": "Коммерческие расходы", "amount": e44, "source": "44"},
            {"label": "Операционная прибыль (расчёт)", "amount": operating, "source": "расчёт", "bold": True},
            {"label": "Прибыль 99 по ОСВ", "amount": profit, "source": "99"},
            {"label": "Расхождение", "amount": profit - operating, "source": "99 − расчёт", "accent": True},
        ],
        "warnings": pnl_warn,
        "closed": abs(profit - operating) <= 1,
    }

    def item(label: str, amount: float, source: str, missing: bool = False) -> dict[str, Any]:
        return {"label": label, "amount": round(amount, 2), "source": source, "missing": missing}

    def ending(label: str, number: str, side: str, source: str) -> dict[str, Any]:
        value = (accounts.get(number) or {}).get("outgoing_" + side)
        return item(label, num(value), source, value is None)

    assets = [
        item("Основные средства", _balance(accounts, "01"), "01"),
        item("Амортизация ОС (минус)", _balance(accounts, "02"), "02"),
        item("Вложения во внеоборотные активы", _balance(accounts, "08"), "08"),
        item("Материалы", _balance(accounts, "10"), "10"),
        item("НДС по приобретённым ценностям", _balance(accounts, "19"), "19"),
        item("Основное производство", _balance(accounts, "20"), "20"),
        item("Готовая продукция", _balance(accounts, "43"), "43", "43" not in accounts),
        item("Касса", _balance(accounts, "50"), "50", "50" not in accounts),
        item("Расчётные счета", _balance(accounts, "51"), "51"),
        item("Спецсчета", _balance(accounts, "55"), "55", "55" not in accounts),
        ending("Авансы поставщикам (60 Дт)", "60", "debit", "60 Дт"),
        ending("Дебиторка покупателей (62 Дт)", "62", "debit", "62 Дт"),
        item("Авансы сотрудникам (70 Дт)", max(0.0, _balance(accounts, "70")), "70"),
        item("Прочие дебиторы (76 Дт)", max(0.0, _balance(accounts, "76")), "76"),
    ]
    liabilities = [
        ending("Поставщики (60 Кт)", "60", "credit", "60 Кт"),
        ending("Кредитовое сальдо расчётов (62 Кт)", "62", "credit", "62 Кт"),
        item("Займы (66)", _balance(accounts, "66"), "66", "66" not in accounts),
        item("Займы (67)", _balance(accounts, "67"), "67", "67" not in accounts),
        item("Налоги (68 Кт)", max(0.0, -_balance(accounts, "68")), "68"),
        item("Взносы (69 Кт)", max(0.0, -_balance(accounts, "69")), "69"),
        item("Оплата труда (70 Кт)", max(0.0, -_balance(accounts, "70")), "70"),
        item("Прочие кредиторы (76 Кт)", max(0.0, -_balance(accounts, "76")), "76"),
    ]
    equity = [
        item("Уставный капитал (80)", -_balance(accounts, "80"), "80", "80" not in accounts),
        item("Нераспределённая прибыль (84)", -_balance(accounts, "84"), "84", "84" not in accounts),
        item("Прибыль 99", -_balance(accounts, "99"), "99"),
    ]
    assets_total = sum(x["amount"] for x in assets)
    liabilities_total = sum(x["amount"] for x in liabilities)
    equity_total = sum(x["amount"] for x in equity)
    diff = assets_total - liabilities_total - equity_total
    missing = [x["source"] for x in assets + liabilities + equity if x.get("missing")]
    balance_warn = ["Черновик управленческого баланса, не бухгалтерская отчётность."]
    if missing:
        balance_warn.append("Нет счетов: " + ", ".join(dict.fromkeys(missing)) + ". Баланс неполный.")
    if abs(diff) > 1:
        balance_warn.append(f"Актив и пассив не сходятся на {diff:,.2f} ₽ — это ожидаемо при незакрытых счетах.")
    balance = {
        "assets": assets, "liabilities": liabilities, "equity": equity,
        "assets_total": round(assets_total, 2),
        "liabilities_total": round(liabilities_total, 2),
        "equity_total": round(equity_total, 2),
        "diff": round(diff, 2),
        "warnings": balance_warn,
        "balanced": abs(diff) <= 1,
        "missing": list(dict.fromkeys(missing)),
    }

    items = bank_ops.get("items") or []
    months: dict[str, dict[str, float]] = {}
    cats: dict[str, dict[str, float]] = {}
    inflow = outflow = 0.0
    for op in items:
        try:
            amount_in = float(op.get("income") or 0)
            amount_out = float(op.get("outcome") or 0)
        except (TypeError, ValueError):
            continue
        direction = "in" if amount_in and not amount_out else "out"
        amount = amount_in if direction == "in" else amount_out
        if not amount:
            continue
        if direction == "in":
            inflow += amount
        else:
            outflow += amount
        date = str(op.get("date") or "")[:7]
        if date:
            row = months.setdefault(date, {"in": 0.0, "out": 0.0})
            row[direction] += amount
        cat = _dds_category(str(op.get("purpose") or ""), direction)
        c = cats.setdefault(cat, {"in": 0.0, "out": 0.0})
        c[direction] += amount
    dds = {
        "inflow": round(inflow, 2),
        "outflow": round(outflow, 2),
        "net": round(inflow - outflow, 2),
        "count": len(items),
        "period": bank_ops.get("period"),
        "synced_at": bank_ops.get("synced_at"),
        "months": [{"month": k, **{kk: round(vv, 2) for kk, vv in v.items()}} for k, v in sorted(months.items())],
        "categories": sorted(
            [{"name": k, "in": round(v["in"], 2), "out": round(v["out"], 2)} for k, v in cats.items()],
            key=lambda x: max(x["in"], x["out"]), reverse=True,
        ),
        "warnings": [
            "Черновик: Альфа-Банк полностью + 3 операции ВТБ.",
            "ВТБ: автоматический обмен не подтверждён; касса 50 отсутствует — это не полный ДДС.",
        ],
        "bank_only": False,
    }
    return {"pnl": pnl, "balance": balance, "dds": dds}


def account(accounts: dict[str, Any], number: str) -> dict[str, Any]:
    return accounts.get(number) or {
        "name": "",
        "incoming_debit": 0,
        "incoming_credit": 0,
        "turnover_debit": 0,
        "turnover_credit": 0,
        "outgoing_debit": 0,
        "outgoing_credit": 0,
    }


def _account_details() -> dict[str, Any]:
    return {name: read_json(config.DATA_DIR / (name + ".json"), {}) or {}
            for name in ("creditors", "debtors", "loans")}


def build_snapshot() -> dict[str, Any]:
    osv = read_json(config.DATA_DIR / "osv.json", {}) or {}
    context = read_json(config.DATA_DIR / "context.json", {}) or {}
    documents = read_json(config.DATA_DIR / "documents.json", {}) or {}
    details = _account_details()
    creditors = details["creditors"]
    loans = details["loans"]
    bank_ops = read_json(config.DATA_DIR / "bank_operations.json", {}) or {}
    direct = read_json(config.DATA_DIR / "direct_bank.json", {}) or {}
    cash_actual = {}
    ens_report = read_json(config.DATA_DIR / "ens_balance.json", {}) or {}
    audit = read_json(AUDIT_PATH, {}) or {}
    accounts = osv.get("accounts") or {}
    m = osv.get("metrics") or {}

    cash_osv = num(m.get("cash"))
    now = datetime.now(timezone.utc)
    # ОСВ 51 — остаток «по учёту». Для «Денег» показываем ОБА остатка: учёт и банк.
    # ОСВ не подменяет банк; если банка нет — честно «нет данных».
    bank = direct_balances(direct, now)
    for key, item in zip(("alfa", "vtb"), bank["accounts"]):
        cash_actual[key + "_confirmed"] = item["confirmed"]
        if item["confirmed"]:
            cash_actual[key] = item["amount"]
            cash_actual[key + "_as_of"] = item["as_of"]
    cash_actual.update(as_of=bank["as_of"], total=bank["amount"], source=bank["source"])
    cash = num(bank.get("amount"))
    cash_confirmed = bool(bank.get("known") and not bank.get("stale"))
    cash_as_of = bank.get("as_of")
    cash_stale_days = bank.get("stale_days")
    cash_error = str(bank.get("error") or "")
    money = _money_block(cash_osv, osv, bank)
    context = source_context(context, osv, ens_report, bank, now, bank_ops.get("exchange"))
    freshness = _freshness(osv, context, bank_ops, cash_actual, now, documents, details)
    ar_debit = num_or(accounts.get("62") or {}, "outgoing_debit", num(m.get("ar_debit")))
    ar_credit = num_or(accounts.get("62") or {}, "outgoing_credit", num(m.get("ar_credit")))
    ap_debit = num_or(accounts.get("60") or {}, "outgoing_debit", num(m.get("ap_debit")))
    ap_credit = num_or(accounts.get("60") or {}, "outgoing_credit", num(m.get("ap_credit")))
    vat = num(m.get("vat_payable"))
    ndfl = num(m.get("ndfl_payable"))
    contrib = num(m.get("contrib_payable"))
    payroll = num(m.get("payroll_payable"))
    enp = num(account(accounts, "68.енп").get("outgoing_debit"))
    revenue_gross = num(m.get("revenue_gross"))
    revenue_vat = num(m.get("revenue_vat"))
    revenue_net = num(m.get("revenue_net"))
    profit_99 = num(m.get("profit_99"))

    audit_head = audit.get("headline") or {}
    old = {
        "revenue_gross": num(audit_head.get("revenue_gross_ytd")),
        "revenue_net": num(audit_head.get("revenue_net_ytd")),
        "revenue_vat": num(audit_head.get("revenue_vat_ytd")),
        "ar": num(audit_head.get("ar_total")),
        "cash": num(audit_head.get("cash_total")),
        "vat_paid": num(audit_head.get("vat_paid")),
        "debt": num(audit_head.get("debt_total")),
        "ap": 0.0,
    }
    delta = {
        "revenue_gross": revenue_gross - old["revenue_gross"],
        "revenue_net": revenue_net - old["revenue_net"],
        "revenue_vat": revenue_vat - old["revenue_vat"],
        "ar": ar_debit - old["ar"],
        "cash": cash - old["cash"] if bank.get("known") else None,
        "vat": vat - old["vat_paid"],
        "ap": ap_credit,
    }

    t = context.get("tax_split") or {}
    vat_current = num_or(t, "vat_current", old["vat_paid"])
    vat_allocated = num_or(t, "vat_q3_allocated", num_or(t, "vat_allocated", vat_current))
    ndfl_allocated = num_or(t, "ndfl_allocated", 0.0)
    contrib_allocated = num_or(t, "contrib_allocated", 0.0)
    enp_paid = num_or(t, "enp_paid", enp)
    enp_allocated = num_or(t, "enp_allocated", vat_allocated + ndfl_allocated + contrib_allocated)
    enp_unallocated = num_or(t, "enp_unallocated", enp_paid - enp_allocated)
    tax_current_accrued = num_or(t, "current_accrued", vat_current + ndfl + contrib)
    tax_current_gap = num_or(t, "current_gap", tax_current_accrued - enp_allocated)
    tax_current_net = num_or(t, "current_net", tax_current_gap - enp_unallocated)
    delta["vat_current"] = vat_current - old["vat_paid"]

    missing = osv.get("missing_accounts") or []
    warnings = list(osv.get("warnings") or [])
    for item in bank["accounts"]:
        if not item["confirmed"]:
            warnings.append(item["bank"] + " · " + item["status"] + " · проверено " + fmt_datetime(item["checked_at"]))
    if ens_report.get("balance") is None:
        warnings.append("ЕНС · требуется снимок сальдо из ФНС или Контур.Экстерна.")
    elif not is_today(ens_report.get("synced_at"), now):
        warnings.append(f"ЕНС · последнее сальдо {rub_text(ens_report['balance'])} на {fmt_date(ens_report['as_of'])}.")
    warnings = [w for w in warnings if not ("68.фл" in w and "69" in w)]
    # Старые предупреждения аудита больше не актуальны: 60 и 62 уже видны в новом дашборде.
    warnings = [w for w in warnings if not (
        ("60 кредит" in w and "старом дашборде" in w) or
        ("62 кредит" in w and "аванс" in w.lower())
    )]
    if ar_credit > 1_000_000:
        warnings.append(f"Кредитовое сальдо счёта 62 по ОСВ: {ar_credit:,.2f} ₽. Состав остатка сверяется по договорам.")
    tax_as_of = t.get("as_of") or context.get("synced_at")
    current_tax = bool(t) and is_today(t.get("as_of"), now)
    if current_tax and (tax_current_net > 0 or enp_unallocated > 0):
        warnings.append(f"Расчёт по регистру на {fmt_date(tax_as_of)} · расхождение {rub_text(tax_current_net)}, остаток ЕНП {rub_text(enp_unallocated)}.")
    elif not current_tax and not is_today(ens_report.get("synced_at"), now):
        warnings.append(f"Налоги · последняя разбивка по начислениям и зачетам на {fmt_date(tax_as_of)}. Требуется обновить регистр.")
    if "80" in missing:
        capital = read_json(config.DATA_DIR / "capital_registry.json", {}) or {}
        detail = f" По выписке ЕГРЮЛ на {fmt_date(capital['as_of'])} капитал {rub_text(capital['amount'])}." if capital.get("amount") is not None else ""
        warnings.append("Уставный капитал · в ОСВ отсутствует строка 80." + detail + " Требуется сверка проводки по счетам 75 и 80.")

    bank_snapshot = dict(context.get("bank", {}) or {}, exchange=bank_ops.get("exchange") or {})
    bank_snapshot["accounts"] = [dict(a) for a in bank_snapshot.get("accounts", [])]
    for a in bank_snapshot["accounts"]:
        key = "vtb" if "ВТБ" in a.get("bank", "").upper() else "alfa" if "АЛЬФА" in a.get("bank", "").upper() else None
        a["balance"] = cash_actual.get(key)
        a["last_sync"] = cash_actual.get(str(key) + "_as_of")
    bank_snapshot.update(balance_total=bank["amount"], as_of=bank["as_of"], actual=cash_actual, stale=bank["stale"])

    risk_context = dict(context)
    risk_context["loans"] = loans
    risks = build_risks(
        cash=cash, ar_debit=ar_debit, ar_credit=ar_credit, ap_credit=ap_credit,
        vat=vat, ndfl=ndfl, contrib=contrib, payroll=payroll, profit_99=profit_99,
        missing=missing, context=risk_context,
    )

    return {
        "meta": {
            "company": config.COMPANY,
            "inn": config.COMPANY_INN,
            "kpp": config.COMPANY_KPP,
            "as_of": osv.get("synced_at") or context.get("synced_at"),
            "synced_at": osv.get("synced_at"),
            "version": config.APP_VERSION,
            "ai_enabled": bool(config.AI_API_KEY),
            "ai_model": config.AI_MODEL if config.AI_API_KEY else None,
            "freshness_stale": freshness["stale"],
            "disclaimer": "Управленческий снимок по данным Контура. Не является налоговой декларацией. Подписание и отправка не выполняются.",
        },
        "osv": {
            "source": osv.get("source", "evrika.osv"),
            "period": osv.get("period"),
            "synced_at": osv.get("synced_at"),
            "row_count": osv.get("row_count"),
            "source_rows": osv.get("source_rows"),
            "row_summary": osv.get("row_summary"),
            "accounts": [
                {
                    "number": key,
                    "name": value.get("name", ""),
                    "incoming_debit": num(value.get("incoming_debit")),
                    "incoming_credit": num(value.get("incoming_credit")),
                    "turnover_debit": num(value.get("turnover_debit")),
                    "turnover_credit": num(value.get("turnover_credit")),
                    "outgoing_debit": num(value.get("outgoing_debit")),
                    "outgoing_credit": num(value.get("outgoing_credit")),
                }
                for key, value in sorted(accounts.items(), key=lambda kv: kv[0])
            ],
            "missing_accounts": missing,
            "warnings": warnings,
        },
        "metrics": {
            "revenue_gross": revenue_gross,
            "revenue_vat": revenue_vat,
            "revenue_net": revenue_net,
            "ar_debit": ar_debit,
            "ar_credit": ar_credit,
            "ar_net": ar_debit - ar_credit,
            "ap_debit": ap_debit,
            "ap_credit": ap_credit,
            "ap_net": ap_credit - ap_debit,
            "cash": bank["amount"],
            "cash_confirmed": cash_confirmed,
            "cash_as_of": cash_as_of,
            "cash_stale_days": cash_stale_days,
            "cash_osv": cash_osv,
            "cash_error": cash_error,
            "vat_payable": vat,
            "vat_current": vat_current,
            "vat_input": num(m.get("vat_input")),
            "ndfl_payable": ndfl,
            "ndfl_allocated": ndfl_allocated,
            "contrib_payable": contrib,
            "contrib_allocated": contrib_allocated,
            "payroll_payable": payroll,
            "enp_asset": enp,
            "enp_paid": enp_paid,
            "enp_allocated": enp_allocated,
            "enp_unallocated": enp_unallocated,
            "tax_current_accrued": tax_current_accrued,
            "tax_current_gap": tax_current_gap,
            "tax_current_net": tax_current_net,
            "materials": num(m.get("materials")),
            "goods": num(m.get("goods")),
            "rbp": num(m.get("rbp")),
            "fixed_assets_acquisition": num(m.get("fixed_assets_acquisition")),
            "profit_99": num(m.get("profit_99")),
            "obligations_total": ap_credit + ar_credit,
            "ap_to_cash": (ap_credit / cash) if cash else None,
        },
        "reports": build_reports(
            accounts=accounts, metrics={
                "revenue_net": revenue_net, "revenue_vat": revenue_vat,
                "ar_debit": ar_debit, "ar_credit": ar_credit,
                "profit_99": profit_99,
            }, bank_ops=bank_ops, creditors=creditors, loans=loans,
        ),
        "bank": bank_snapshot,
        "money": money,
        "freshness": freshness,
        "cash_actual": cash_actual,
        "cash_confirmed": cash_confirmed,
        "cash_as_of": cash_as_of,
        "cash_stale_days": cash_stale_days,
        "cash_osv": cash_osv,
        "cash_error": cash_error,
        "tax_split": {
            **t,
            "as_of": tax_as_of,
            "current": current_tax,
            "vat_current": vat_current,
            "vat_allocated": vat_allocated,
            "ndfl_allocated": ndfl_allocated,
            "contrib_allocated": contrib_allocated,
            "enp_paid": enp_paid,
            "enp_allocated": enp_allocated,
            "enp_unallocated": enp_unallocated,
            "current_accrued": tax_current_accrued,
            "current_gap": tax_current_gap,
            "current_net": tax_current_net,
        },
        "ens_setup": context.get("ens_setup", {}),
        "ens_balance": ens_report,
        "extern": context.get("extern", {}),
        "acts": context.get("acts", []),
        "documents": documents,
        "creditors": creditors,
        "debtors": details["debtors"],
        "loans": loans,
        "bank_operations": {
            "synced_at": bank_ops.get("synced_at"),
            "period": bank_ops.get("period"),
            "count": bank_ops.get("count", 0),
            "outgoing_count": bank_ops.get("outgoing_count", 0),
            "outgoing_sum": bank_ops.get("outgoing_sum", 0),
        },
        "nds": context.get("nds", {}),
        "sources": context.get("sources", []),
        "audit": {
            "source": "audit/2026-Q3 + КОНТЕКСТ",
            "old": old,
            "delta": delta,
        },
        "risks": risks,
        "actions": build_actions(risks),
        "chat_suggestions": [
            "Сколько сейчас денег и где они лежат?",
            "Какая дебиторка и кредиторка по ОСВ?",
            "Что с НДС и налогами?",
            "Почему прибыль не 37 тысяч, а 7,17 млн?",
            "Какие акты сверки ждут подписи?",
            "Что делать в первую очередь?",
        ],
    }


def build_risks(*, cash: float, ar_debit: float, ar_credit: float, ap_credit: float,
                 vat: float, ndfl: float, contrib: float, payroll: float,
                 profit_99: float, missing: list[str], context: dict[str, Any]) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    risks.append({
        "severity": "critical",
        "tag": "Деньги",
        "title": f"Кредиторка поставщикам {ap_credit:,.2f} ₽",
        "detail": "Конечное кредитовое сальдо счёта 60 по последней ОСВ.",
        "amount": ap_credit,
        "action": "Сверить задолженность с расшифровкой по поставщикам",
    })
    if ar_credit > 0:
        risks.append({
            "severity": "critical",
            "tag": "Учёт",
            "title": f"Кредитовое сальдо счёта 62 — {ar_credit:,.2f} ₽",
            "detail": f"Дебетовое сальдо покупателей учитывается отдельно и составляет {ar_debit:,.2f} ₽.",
            "amount": ar_credit,
            "action": "Сверить состав кредитового остатка по договорам",
        })
    if is_today((context.get("tax_split") or {}).get("as_of"), datetime.now(timezone.utc)):
        t = context.get("tax_split") or {}
        vat_current = num_or(t, "vat_current", 0.0)
        ndfl_alloc = num(t.get("ndfl_allocated")) or 0.0
        contrib_alloc = num(t.get("contrib_allocated")) or 0.0
        enp_paid = num(t.get("enp_paid")) or 0.0
        enp_allocated = num(t.get("enp_allocated")) or 0.0
        enp_unallocated = num_or(t, "enp_unallocated", 0.0)
        current_accrued = num_or(t, "current_accrued", vat_current + ndfl + contrib)
        current_gap = num_or(t, "current_gap", current_accrued - enp_allocated)
        current_net = num_or(t, "current_net", current_gap - enp_unallocated)
        risks.append({
            "severity": "high",
            "tag": "Налоги",
            "title": f"Текущие налоги: {current_net:,.2f} ₽ не покрыто",
            "detail": (
                f"НДС III кв. — {vat_current:,.2f} ₽, оплачен. НДФЛ — {ndfl:,.2f} ₽, зачтено {ndfl_alloc:,.2f} ₽. "
                f"Взносы — {contrib:,.2f} ₽, зачтено {contrib_alloc:,.2f} ₽. "
                f"Оплачено ЕНП {enp_paid:,.2f} ₽, зачтено {enp_allocated:,.2f} ₽, не разнесено {enp_unallocated:,.2f} ₽. "
                f"Расхождение {current_gap:,.2f} ₽; после зачёта неразнесённого — {current_net:,.2f} ₽."
            ),
            "amount": current_net,
            "action": "Разнести ЕНП и закрыть остаток",
        })
    if payroll > 0:
        risks.append({
            "severity": "high",
            "tag": "Зарплата",
            "title": "Зарплата 70 не закрыта",
            "detail": f"70 Кт — {payroll:,.2f} ₽ зарплата к выплате. Это не налог: НДФЛ и взносы учтены отдельно в текущей сверке.",
            "amount": payroll,
            "action": "Закрыть 70 и выплатить зарплату",
        })
    if "90.02" in missing:
        risks.append({
            "severity": "high",
            "tag": "Учёт",
            "title": "90.02 отсутствует — прибыль не итоговая",
            "detail": f"Расходы 26/25/44 не закрыты, 01/02 нет, JCB на 08.04. Прибыль 99 — {profit_99:,.2f} ₽ до закрытия, а не чистая прибыль.",
            "amount": profit_99,
            "action": "Закрыть 26/25/44, ввести ОС, посчитать амортизацию",
        })
    if context.get("acts"):
        risks.append({
            "severity": "medium",
            "tag": "Акты",
            "title": f"{len(context['acts'])} акта сверки ждут подписи",
            "detail": "В Диадоке: Спутник Сервис и ЦМТ. Подписание не выполняется автоматически.",
            "amount": 0,
            "action": "Проверить и подписать вручную",
        })
    for quarter in context.get("nds", {}).get("periods", []):
        count = sum(quarter.get(k, {}).get("differences", 0) for k in ("purchases", "sales"))
        if count:
            risks.append(dict(severity="medium", tag="НДС+", title=f"Счета-фактуры с расхождениями: {count}",
                              detail=quarter["period"], amount=0, action="Проверить книги в НДС+"))
    return risks


def build_actions(risks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    actions = []
    for r in risks[:6]:
        actions.append({
            "priority": "P0" if r["severity"] == "critical" else "P1" if r["severity"] == "high" else "P2",
            "title": r["action"],
            "detail": r["title"],
            "amount": r["amount"],
        })
    return actions


def health() -> dict[str, Any]:
    osv = read_json(config.DATA_DIR / "osv.json", {}) or {}
    context = read_json(config.DATA_DIR / "context.json", {}) or {}
    bank_ops = read_json(config.DATA_DIR / "bank_operations.json", {}) or {}
    direct = read_json(config.DATA_DIR / "direct_bank.json", {}) or {}
    ens = read_json(config.DATA_DIR / "ens_balance.json", {}) or {}
    cash_actual = {}
    documents = read_json(config.DATA_DIR / "documents.json", {}) or {}
    now = datetime.now(timezone.utc)
    bank = direct_balances(direct, now)
    for key, item in zip(("alfa", "vtb"), bank["accounts"]):
        cash_actual[key + "_confirmed"] = item["confirmed"]
        if item["confirmed"]:
            cash_actual[key] = item["amount"]
            cash_actual[key + "_as_of"] = item["as_of"]
    cash_actual.update(as_of=bank["as_of"], total=bank["amount"], source=bank["source"])
    context = source_context(context, osv, ens, bank, now, bank_ops.get("exchange"))
    freshness = _freshness(osv, context, bank_ops, cash_actual, now, documents, _account_details())
    return {
        "ok": bool(osv) and bool(context),
        "osv_synced_at": osv.get("synced_at"),
        "context_synced_at": context.get("synced_at"),
        "sources": context.get("sources", []),
        "ai_enabled": bool(config.AI_API_KEY),
        "ai_model": config.AI_MODEL if config.AI_API_KEY else None,
        "freshness": {
            "stale": freshness["stale"],
            "banner": freshness["banner"],
            "threshold_hours": freshness["threshold_hours"],
            "sources": freshness["sources"],
        },
        "money": {
            "accounting": {
                "label": "По учёту (ОСВ, счёт 51)",
                "amount": round(num(osv.get("metrics", {}).get("cash")), 2),
                "as_of": osv.get("synced_at"),
            },
            "bank": {
                "label": "По банку (последняя выписка)",
                "known": bank["known"],
                "amount": bank["amount"],
                "as_of": bank["as_of"],
                "stale": bank["stale"],
                "age_text": bank["age_text"],
            },
        },
    }
