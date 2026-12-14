"""Чтение сводок по счетам 60 и 62 через строки ОСВ в кабинете Эврики."""
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from kontur_osv import cdp, osv_period


def cents(value):
    cleaned = re.sub(r"[\s₽]", "", str(value)).replace(",", ".")
    if cleaned in ("", "—", "–", "-"):
        return 0
    amount = Decimal(cleaned)
    if not amount.is_finite() or amount != amount.quantize(Decimal("0.01")):
        raise ValueError("сумма отчёта не выражена в копейках")
    return int(amount * 100)


def read_account(number, org, day, target):
    import json
    from datetime import date
    date_to = date.fromisoformat(day)
    period = osv_period(date_to)
    body = dict(accountNumber=number, analyticsKeys=[None]*3, period=period,
                analyticsHierarchy=[1, 12], offset=0, limit=50)
    ws, _ = cdp.connect("evrika")
    rows = []
    seen = set()
    try:
        while True:
            report = cdp.evaluate(ws, """(async () => {
              const r = await fetch('/Api/Analysis/GetAccountOsv?organizationId=' + %s, {
                method:'PUT', headers:{'Content-Type':'application/json','Application-Identity':'Evrika.Front.ReactUI'},
                body:JSON.stringify(%s)});
              if(!r.ok) throw Error(r.status);
              return await r.json();
            })()""" % (json.dumps(org), json.dumps(body)))
            items = report["items"]
            for item in items:
                key = json.dumps(item["analyticsKey"], sort_keys=True)
                if key in seen:
                    raise ValueError("повтор аналитики в детализации")
                seen.add(key)
                ending = item["turnoverBalance"]["outgoingBalance"]
                rows.append(dict(name=item["name"], debit=cents(ending["debit"]["sum"]),
                                 credit=cents(ending["credit"]["sum"])))
            if len(items) < body["limit"]:
                break
            body["offset"] += len(items)
        if not rows or any(sum(r[k] for r in rows) != cents(target["outgoing_"+k])
                           for k in ("debit", "credit")):
            raise ValueError("итоги контрагентов расходятся с ОСВ")
        return rows
    finally:
        ws.close()


def main():
    import argparse
    import json
    import os
    import tempfile
    from datetime import datetime, timezone, timedelta
    from kontur_osv import DEFAULT_ORG

    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    osv = json.loads((args.data_dir / "osv.json").read_text())
    today = datetime.now(timezone(timedelta(hours=3))).date().isoformat()
    if osv.get("org_id") != DEFAULT_ORG or (osv.get("period") or {}).get("to") != today:
        raise SystemExit("Для детализации нужна ОСВ выбранной организации за сегодня")
    for number in ("60", "62"):
        try:
            rows = read_account(number, DEFAULT_ORG, today, osv["accounts"][number])
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            print(f"Счёт {number}: {reason[:120]}")
            continue
        meta = dict(source="evrika.account." + number, org_id=DEFAULT_ORG, report_through=today,
                    synced_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        if number == "60":
            files = {"creditors.json": dict(meta,
                     debit_balance=sum(r["debit"] for r in rows) / 100,
                     credit_balance=sum(r["credit"] for r in rows) / 100,
                     creditors=[dict(name=r["name"], net=r["credit"]/100) for r in rows if r["credit"]],
                     advances=[dict(name=r["name"], debit=r["debit"]/100) for r in rows if r["debit"]])}
        else:
            files = {"debtors.json": dict(meta, items=[dict(name=r["name"], debit=r["debit"]/100)
                                                       for r in rows if r["debit"]],
                     credit_items=[dict(name=r["name"], credit=r["credit"]/100) for r in rows if r["credit"]])}
            # Классификация займов требует договоров. Не перезаписываем реестр займов.
        for name, snapshot in files.items():
            with tempfile.NamedTemporaryFile(mode="w", dir=args.data_dir, delete=False, encoding="utf-8") as tmp:
                json.dump(snapshot, tmp, ensure_ascii=False)
            os.replace(tmp.name, args.data_dir / name)
        print(f"Счёт {number}: строки {len(rows)}, сверка Дт и Кт пройдена")


if __name__ == "__main__":
    main()
