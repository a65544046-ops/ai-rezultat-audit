#!/usr/bin/env python3
"""Импорт прошлых исходящих платежей из банковской выписки в казну платформы (paid-заявки).

Идемпотентность: note = bank:op:<id>. Совпадения с уже заведёнными заявками
(сумма + дата + контрагент) пропускаются. Ничего не платит и не подписывает.

Запуск:
  python3 tools/bank_history_to_treasury.py --dry-run
  python3 tools/bank_history_to_treasury.py --run
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SSH_KEY = os.path.expanduser("<SSH_KEY>")
SSH_HOST = "root@"<SERVER_IP>""

RULE_MAP = [
    (r"налог|енп|ндфл|взнос|фнс|казначейств", "АУП", "ЕНП"),
    (r"зарплат|аванс|отпуск|больнич|фот", "АУП", "ФОТ"),
    (r"лизинг|европлан", "", "Лизинг"),
    (r"аренд|офис|фиард", "АУП", "Аренда офиса"),
    (r"гсм|топлив|кардс|азс", "", "ГСМ"),
    (r"ремонт|то |техобслуж|запчаст|шин", "", "ТО и ремонт"),
    (r"банковск|ком\.|комисси|снятие денег", "АУП", "Банковские комиссии"),
    (r"фсс|травматизм|несчастн", "АУП", "Взносы (травматизм)"),
]


def ssh_python(code: str) -> str:
    last = ""
    for attempt in range(4):
        proc = subprocess.run(
            ["ssh", "-i", SSH_KEY, "-o", "BatchMode=yes", "-o", "ConnectTimeout=25", SSH_HOST,
             "docker exec -i finresultat-app-1 python -"],
            input=code, capture_output=True, text=True, timeout=300,
        )
        if proc.returncode == 0:
            return proc.stdout
        last = (proc.stderr or "")[:200]
        import time
        time.sleep(10)
    raise SystemExit("SSH/DB ошибка: " + last)


def load_bank_ops() -> list[dict]:
    out = ssh_python("import json;d=json.load(open('/srv/finresultat/data/live/bank_operations.json'));"
                     "print(json.dumps([o for o in d.get('items',[]) if (o.get('outcome') or 0)>0], ensure_ascii=False))")
    return json.loads(out)


def load_existing() -> list[dict]:
    code = ("import sqlite3,json;c=sqlite3.connect('/srv/finresultat/data/app.db');c.row_factory=sqlite3.Row;"
            "print(json.dumps([dict(r) for r in c.execute("
            "'select id,counterparty,amount,status,paid_at,note,purpose from payment_requests')], ensure_ascii=False))")
    return json.loads(ssh_python(code))


def norm(text: str) -> str:
    text = (text or "").upper().replace("Ё", "Е")
    text = re.sub(r"[«»\"'`]", " ", text)
    text = re.sub(r"\b(ООО|ОАО|ЗАО|ПАО|АО|ИП|ГКФХ)\b", " ", text)
    text = re.sub(r"[^A-ZА-Я0-9]+", " ", text)
    return " ".join(text.split())


def tokens(text: str) -> set[str]:
    return {t for t in norm(text).split() if len(t) >= 3}


def similar(a: str, b: str) -> bool:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) >= 2 or norm(a) == norm(b)


def infer_rules(purpose: str, counterparty: str) -> tuple[str, str]:
    text = (purpose or "") + " " + (counterparty or "")
    for pattern, project, article in RULE_MAP:
        if re.search(pattern, text, re.I):
            return project, article
    return "", ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--min-amount", type=float, default=100.0)
    args = ap.parse_args()

    env = {}
    for line in open(os.path.expanduser("~/rezultat-bot/.env"), encoding="utf-8"):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    url, token = env.get("PLATFORM_URL", ""), env.get("PLATFORM_INGEST_TOKEN", "")

    ops = load_bank_ops()
    existing = load_existing()
    existing_notes = {str(r.get("note") or "") for r in existing}
    skipped_match = skipped_small = 0
    items = []
    for op in ops:
        amount = float(op.get("outcome") or 0)
        if amount <= 0:
            continue
        if amount < args.min_amount:
            skipped_small += 1
            continue
        note = "bank:op:%s" % op.get("id")
        if note in existing_notes:
            skipped_match += 1
            continue
        cp = (op.get("counterparty") or "").strip() or "Банковская операция"
        date = (op.get("date") or "")[:10]
        duplicate = any(
            abs(float(r.get("amount") or 0) - amount) < 0.01
            and similar(cp, r.get("counterparty") or "")
            and (r.get("paid_at") or "")[:10][:7] == date[:7]
            for r in existing
        )
        if duplicate:
            skipped_match += 1
            continue
        project, article = infer_rules(op.get("purpose") or "", cp)
        items.append({
            "note": note,
            "external_id": "bank:%s" % op.get("id"),
            "counterparty": cp[:200],
            "amount": round(amount, 2),
            "purpose": (op.get("purpose") or op.get("operation") or "")[:2000],
            "project": project,
            "expense_article": article,
            "invoice_number": str(op.get("number") or "")[:80],
            "request_date": date,
            "due_date": date,
            "status": "paid",
            "paid_at": date,
            "paid_amount": round(amount, 2),
        })
    print(f"исходящих в выписке: {len(ops)} | к импорту: {len(items)} | "
          f"пропущено дублей: {skipped_match} | мелких (<{args.min_amount:.0f} ₽): {skipped_small}")
    total = sum(i["amount"] for i in items)
    print(f"сумма к импорту: {total:,.2f} ₽")
    if args.dry_run or not args.run:
        for i in items[:10]:
            print("  ", i["paid_at"], i["amount"], i["counterparty"][:45], "|", i["note"])
        return
    if not url or not token:
        raise SystemExit("Нет PLATFORM_URL / PLATFORM_INGEST_TOKEN")
    created = updated = 0
    for start in range(0, len(items), 100):
        batch = items[start:start + 100]
        body = json.dumps({"items": batch, "source": "bank_history"}, ensure_ascii=False).encode()
        req = urllib.request.Request(url.rstrip("/") + "/api/treasury/ingest", data=body,
                                     headers={"Content-Type": "application/json", "X-Ingest-Token": token})
        with urllib.request.urlopen(req, timeout=120) as resp:
            res = json.loads(resp.read())
        created += res.get("created", 0)
        updated += res.get("updated", 0)
        print(f"  пакет {start//100 + 1}: +{res.get('created',0)} / ~{res.get('updated',0)}")
    print(f"итог: создано {created}, обновлено {updated}")


if __name__ == "__main__":
    main()
