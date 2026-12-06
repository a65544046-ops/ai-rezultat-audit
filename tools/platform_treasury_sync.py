#!/usr/bin/env python3
"""Синхронизация заявок казначейства платформы с ботами/фактами оплат.

Источники:
  1) счета из базы бота (~/rezultat-bot/data/bot.db, таблица invoices);
  2) факты оплат, переданные списком (JSON-файл или аргументы) — для отметки paid.

Идемпотентность: ключ note. Запуск:
  python3 tools/platform_treasury_sync.py --run
  python3 tools/platform_treasury_sync.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOT_DB = Path(os.path.expanduser("~/rezultat-bot/data/bot.db"))
BOT_ENV = Path(os.path.expanduser("~/rezultat-bot/.env"))

# Счета из бота, которые уже закрыты оплатой (id -> (paid_at, paid_amount, note))
BOT_PAID = {
    "4": ("2026-11-24", 20240.00, "оплачено 24.11.2026, п/п № 128"),
    "10": ("2026-12-03", 100000.00, "покрыто авансом 400 000 ₽ от 03.12.2026 по договору 001735474"),
}
# Счета-дубли: id -> id основного счёта
BOT_DUP = {"12": "3", "15": "13"}

# Факты оплат вне счетов бота: note -> item
PAID_ITEMS = [
    {
        "note": "manual:fiard-dec-2026-12-03",
        "counterparty": 'ООО "ФИАРД"', "inn": "7734491080", "amount": 52000.00,
        "purpose": "Аренда офиса за декабрь 2026 г. по договору № 66-ФО",
        "project": "АУП", "expense_article": "Аренда офиса",
        "request_date": "2026-12-03", "due_date": "2026-12-05",
        "status": "paid", "paid_at": "2026-12-03",
    },
    {
        "note": "manual:gsm-400k-2026-12-03",
        "counterparty": 'ООО "Онлайн Кардс"', "inn": "6732075238", "amount": 400000.00,
        "purpose": "Предоплата за ГСМ по договору № 001735474 от 12.08.2026 (НДС 22 % — 72 131,15)",
        "project": "АУП", "expense_article": "ГСМ",
        "request_date": "2026-12-03", "due_date": "2026-12-03",
        "status": "paid", "paid_at": "2026-12-03",
    },
    {
        "note": "manual:khapova-2m-2026-12-03",
        "counterparty": "ГКФХ Хапова Людмила Геннадиевна", "inn": "165804377769", "amount": 2000000.00,
        "purpose": "Частичная оплата по договору купли-продажи № 16/07/2026-П от 16.07.2026 за JCB 3CX",
        "project": "Техника", "expense_article": "Покупка техники",
        "request_date": "2026-12-03", "due_date": "2026-12-03",
        "status": "paid", "paid_at": "2026-12-03",
    },
    {
        "note": "manual:salary-nov-2half-2026-12-03",
        "counterparty": "Сотрудники (6 чел.)", "amount": 143550.00,
        "purpose": "Зарплата за вторую половину ноября 2026 г. (6 × 23 925,00 ₽)",
        "project": "АУП", "expense_article": "ФОТ",
        "request_date": "2026-12-03", "due_date": "2026-12-05",
        "status": "paid", "paid_at": "2026-12-04",
    },
    {
        "note": "manual:enp-112796-2026-12-03",
        "counterparty": "Казначейство России (ФНС России)", "inn": "7727406020", "amount": 112796.61,
        "purpose": "Единый налоговый платеж: НДФЛ 21 450,00 + взносы 30 % 91 346,61",
        "project": "АУП", "expense_article": "ЕНП",
        "request_date": "2026-12-03", "due_date": "2026-12-28",
        "status": "paid", "paid_at": "2026-12-03",
    },
    {
        "note": "manual:afanasyeva-gph-2026-12-04",
        "counterparty": "Афанасьева Елена Анатольевна", "amount": 20000.00,
        "purpose": "Оплата по договору ГПХ № 1-ГПХ/2026 от 01.12.2026 за декабрь 2026 г. (НДФЛ удержан)",
        "project": "АУП", "expense_article": "ФОТ",
        "request_date": "2026-12-04", "due_date": "2026-12-05",
        "status": "paid", "paid_at": "2026-12-04",
    },
    {
        "note": "manual:enp-gph-2026-12-04",
        "counterparty": "Казначейство России (ФНС России)", "inn": "7727406020", "amount": 9217.75,
        "purpose": "ЕНП по ГПХ Афанасьевой: НДФЛ 2 988,00 + взносы 27,1 % 6 229,75",
        "project": "АУП", "expense_article": "ЕНП",
        "request_date": "2026-12-04", "due_date": "2026-12-28",
        "status": "paid", "paid_at": "2026-12-04",
    },
]


def read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def bot_items() -> list[dict]:
    if not BOT_DB.exists():
        return []
    conn = sqlite3.connect(BOT_DB)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "select id, supplier, inn, doc_no, doc_date, amount, subject, project, article, status, created_at, bank_account, bank_name, bik, corr_account from invoices order by id"
    ).fetchall()
    items: list[dict] = []
    for row in rows:
        d = dict(row)
        inv_id = str(d["id"])
        row_status = (d.get("status") or "").strip()
        if row_status not in ("pending", "approved") and inv_id not in BOT_PAID:
            continue
        if inv_id in BOT_DUP:
            continue
        supplier = (d.get("supplier") or "").strip()
        if inv_id == "4":
            supplier = "ООО ТК «ПромМаш»"
        if not supplier or supplier.lower() in {"уточнить", "none", "null"}:
            supplier = "Контрагент не распознан (счёт бот id %s)" % inv_id
        amount = float(d.get("amount") or 0)
        if amount <= 0:
            continue
        status = "pending"
        paid_at = ""
        note = ""
        if inv_id in BOT_PAID:
            paid_at, paid_amount, note = BOT_PAID[inv_id]
            status = "paid"
        items.append({
            "note": "bot:inv:%s" % inv_id,
            "external_id": "inv:%s" % inv_id,
            "counterparty": supplier,
            "inn": (d.get("inn") or ""),
            "amount": amount,
            "purpose": (d.get("subject") or "").strip(),
            "project": (d.get("project") or ""),
            "expense_article": (d.get("article") or ""),
            "invoice_number": (d.get("doc_no") or ""),
            "bank_bic": (d.get("bik") or ""),
            "bank_account": (d.get("bank_account") or ""),
            "bank_name": (d.get("bank_name") or ""),
            "request_date": (d.get("created_at") or "")[:10],
            "due_date": "",
            "status": status,
            "paid_at": paid_at,
            "paid_amount": amount if status == "paid" else None,
        })
    conn.close()
    return items


def post(items: list[dict], url: str, token: str) -> dict:
    body = json.dumps({"items": items, "source": "platform_treasury_sync"}, ensure_ascii=False).encode()
    req = urllib.request.Request(url.rstrip("/") + "/api/treasury/ingest", data=body,
                                 headers={"Content-Type": "application/json", "X-Ingest-Token": token})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--run", action="store_true")
    args = ap.parse_args()
    env = read_env(BOT_ENV)
    url = env.get("PLATFORM_URL", "https://airezultat.ru")
    token = env.get("PLATFORM_INGEST_TOKEN", "")
    items = bot_items() + PAID_ITEMS
    for it in items:
        if it.get("status") == "paid" and it.get("paid_amount") is None:
            it["paid_amount"] = it["amount"]
            it["paid_at"] = it.get("paid_at") or "2026-12-04"
    print("заявок к отправке:", len(items),
          "| pending:", sum(1 for i in items if i["status"] == "pending"),
          "| paid:", sum(1 for i in items if i["status"] == "paid"))
    if args.dry_run or not args.run:
        for it in items:
            print("  ", it["status"], it["amount"], it["counterparty"][:40], "|", it["note"])
        return
    if not token:
        print("ОШИБКА: нет PLATFORM_INGEST_TOKEN в", BOT_ENV)
        sys.exit(1)
    res = post(items, url, token)
    print("результат:", json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
