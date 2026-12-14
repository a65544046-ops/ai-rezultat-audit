#!/usr/bin/env python3
"""Живой сбор ОСВ из Контур.Эврики через открытую сессию браузера (CDP).

Никаких ручных файлов: читает тот же API, что и кабинет Эврики.
Только чтение. Ничего не сохраняет и не отправляет в Контур.

Запуск:
    python3 Дашборд/collector/kontur_osv.py
    python3 Дашборд/collector/kontur_osv.py --json

Требования:
    - браузер DSH-Kontur-Browser запущен с CDP на 127.0.0.1:9224;
    - в нём открыта живая сессия Контур.Эврики (ООО «Результат»).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
import urllib.parse
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import cdp  # noqa: E402

DEFAULT_ORG = "c3647d25-7d30-4490-93a2-fe14137c35a8"
EVRIKA_ANALYSIS = "https://evrika.kontur.ru/IB/Analysis?organizationId={org}#/bookkeeping/osv"
OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "live"


def new_tab(url: str = "about:blank") -> dict:
    req = urllib.request.Request(
        "http://127.0.0.1:" + os.environ.get("FIN_CDP_PORT", "9224") + "/json/new?" + urllib.parse.quote(url, safe=":/?#=&%"),
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def ensure_evrika(org: str) -> None:
    """Если вкладки Эврики нет, открывает её. Не закрывает существующие."""
    try:
        cdp.pick_target("evrika")
        return
    except SystemExit:
        pass
    tab = new_tab("about:blank")
    ws = cdp.WS(tab["webSocketDebuggerUrl"])
    try:
        ws.call("Page.enable")
        ws.call("Page.navigate", {"url": EVRIKA_ANALYSIS.format(org=org)})
        time.sleep(6)
    finally:
        ws.close()


def osv_period(through: date) -> dict:
    # The report API excludes periodTo. Keep the published report date inclusive.
    stop = through + timedelta(days=1)
    return {
        "periodFrom": {"year": through.year, "month": 1, "day": 1},
        "periodTo": {"year": stop.year, "month": stop.month, "day": stop.day},
    }


def fetch_osv(org: str) -> dict:
    ensure_evrika(org)
    ws, target = cdp.connect("evrika")
    try:
        through = datetime.now(timezone(timedelta(hours=3))).date()
        body = {"period": osv_period(through)}
        expr = """
        (async () => {
          const org = %s;
          const body = %s;
          const r = await fetch('/Api/Analysis/GetOsv?organizationId=' + encodeURIComponent(org), {
            method: 'PUT',
            credentials: 'same-origin',
            headers: {
              'Content-Type': 'application/json',
              'Accept': 'application/json',
              'Application-Identity': 'Evrika.Front.ReactUI'
            },
            body: JSON.stringify(body)
          });
          const text = await r.text();
          if (!r.ok) return {__error: true, status: r.status, text: text.slice(0, 1000)};
          return JSON.parse(text);
        })()
        """ % (json.dumps(org), json.dumps(body, ensure_ascii=False))
        ws.sock.settimeout(115)
        data = cdp.evaluate(ws, expr, await_promise=True)
        if not isinstance(data, dict) or data.get("__error"):
            raise RuntimeError(f"OSV API error: {data}")
        return {"data": data, "target": target.get("url", ""), "period": {"from": through.replace(month=1, day=1).isoformat(), "to": through.isoformat()}}
    finally:
        ws.close()


def flatten(items: list[dict]) -> list[dict]:
    out: list[dict] = []
    for item in items or []:
        out.append(item)
        out.extend(flatten(item.get("subItems") or []))
    return out


def num(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def tb(item: dict) -> dict:
    x = item.get("turnoverBalance") or {}
    return {
        "incoming_debit": num((x.get("incomingBalance") or {}).get("debit", {}).get("sum")),
        "incoming_credit": num((x.get("incomingBalance") or {}).get("credit", {}).get("sum")),
        "turnover_debit": num((x.get("turnover") or {}).get("debit", {}).get("sum")),
        "turnover_credit": num((x.get("turnover") or {}).get("credit", {}).get("sum")),
        "outgoing_debit": num((x.get("outgoingBalance") or {}).get("debit", {}).get("sum")),
        "outgoing_credit": num((x.get("outgoingBalance") or {}).get("credit", {}).get("sum")),
    }


def normalize(raw: dict, org: str, source_url: str) -> dict:
    rows = flatten(raw.get("items") or [])
    accounts: dict[str, dict] = {}
    source_rows = []
    repeated = []
    unnumbered = 0
    for row in rows:
        account_info = row.get("account") or {}
        number = str(account_info.get("number") or "").strip()
        label = account_info.get("name") or row.get("name") or row.get("title") or ""
        if not isinstance(label, str):
            label = ""
        values = tb(row) if row.get("turnoverBalance") else {}
        source_rows.append({"number": number, "name": label, **values})
        if not number:
            unnumbered += 1
            continue
        if number in accounts:
            repeated.append(number)
            continue
        accounts[number] = {"name": label, **tb(row)}

    def acc(n: str) -> dict:
        return accounts.get(n, {"name": "", "incoming_debit": 0, "incoming_credit": 0,
                                "turnover_debit": 0, "turnover_credit": 0,
                                "outgoing_debit": 0, "outgoing_credit": 0})

    revenue_gross = acc("90.01")["outgoing_credit"]
    revenue_vat = acc("90.03")["outgoing_debit"]
    revenue_net = revenue_gross - revenue_vat
    ar_debit = acc("62")["outgoing_debit"]
    ar_credit = acc("62")["outgoing_credit"]
    ap_debit = acc("60")["outgoing_debit"]
    ap_credit = acc("60")["outgoing_credit"]
    cash = acc("51")["outgoing_debit"]
    vat_payable = acc("68.ндс")["outgoing_credit"]
    vat_input = acc("19")["outgoing_debit"]
    ndfl_payable = acc("68.фл")["outgoing_credit"]
    contrib_payable = acc("69")["outgoing_credit"]
    payroll_payable = acc("70")["outgoing_credit"]

    missing = [a for a in ["01", "02", "20", "43", "50", "55", "66", "67", "75", "80", "90.02"] if a not in accounts]
    warnings = []
    if "08.04" in accounts and acc("08.04")["outgoing_debit"] > 0 and "01" not in accounts:
        warnings.append("08.04 не переведён в 01: основное средство не введено в эксплуатацию")
    if "90.02" not in accounts:
        warnings.append("90.02 отсутствует: расходы 26/25/44 не закрыты, прибыль 99 не итоговая")
    if ar_credit > 1_000_000:
        warnings.append("62 кредит > 1 млн: поступления, вероятно, учтены как авансы, а не как займы 66/67")
    if ap_credit > 1_000_000:
        warnings.append("60 кредит > 1 млн: кредиторская задолженность не отражена в старом дашборде")
    if payroll_payable > 100_000:
        warnings.append("70 кредит: зарплата к выплате не закрыта/не проведена")
    if ndfl_payable > 0 or contrib_payable > 0:
        warnings.append("68.фл/69 кредит: НДФЛ и взносы числятся к уплате")

    return {
        "source": "evrika.osv",
        "org_id": org,
        "source_url": source_url,
        "synced_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "accounts": accounts,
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
            "cash": cash,
            "vat_payable": vat_payable,
            "vat_input": vat_input,
            "ndfl_payable": ndfl_payable,
            "contrib_payable": contrib_payable,
            "payroll_payable": payroll_payable,
            "materials": acc("10")["outgoing_debit"],
            "goods": acc("41")["outgoing_debit"],
            "rbp": acc("97")["outgoing_debit"],
            "fixed_assets_acquisition": acc("08.04")["outgoing_debit"],
            "profit_99": acc("99")["outgoing_credit"] - acc("99")["outgoing_debit"],
        },
        "missing_accounts": missing,
        "warnings": warnings,
        "row_count": len(source_rows),
        "source_rows": source_rows,
        "row_summary": {"accounts": len(accounts), "unnumbered": unnumbered, "repeated": repeated},

    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", default=DEFAULT_ORG)
    parser.add_argument("--json", action="store_true", help="вывести нормализованные данные")
    parser.add_argument("--save", action="store_true", default=True, help="сохранить в data/live")
    parser.add_argument("--no-save", dest="save", action="store_false")
    parser.add_argument("--out-dir", default=os.environ.get("FIN_DATA_DIR", str(OUT_DIR)))
    args = parser.parse_args()

    result = fetch_osv(args.org)
    raw = result["data"]
    norm = normalize(raw, args.org, result["target"])
    norm["period"] = result["period"]
    for row in flatten(raw.get("items") or []):
        if (row.get("account") or {}).get("number") in ("60", "62"):
            children = row.get("subItems") or []
            # Структура отчёта без названий и сумм контрагентов.
            print(f"Счёт {row['account']['number']}: дочерних строк {len(children)}; "
                  f"поля строки {','.join(sorted(row))}; "
                  f"поля детализации {','.join(sorted(children[0])) if children else 'нет'}",
                  file=sys.stderr)
    if not norm["accounts"] or not norm["row_count"]:
        raise ValueError("Эврика вернула пустую ОСВ")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.save:
        (out_dir / "osv.json").write_text(json.dumps(norm, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (out_dir / "osv-raw.json").write_text(json.dumps(raw, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(norm, ensure_ascii=False, indent=2))
        return

    m = norm["metrics"]
    print(f"ОСВ · {norm['synced_at']} · строк {norm['row_count']}")
    print(f"  выручка с НДС      {m['revenue_gross']:>15,.2f}")
    print(f"  НДС в выручке      {m['revenue_vat']:>15,.2f}")
    print(f"  выручка без НДС    {m['revenue_net']:>15,.2f}")
    print(f"  дебиторка 62 Дт    {m['ar_debit']:>15,.2f}")
    print(f"  авансы/займы 62 Кт {m['ar_credit']:>15,.2f}")
    print(f"  кредиторка 60 Кт   {m['ap_credit']:>15,.2f}")
    print(f"  деньги 51          {m['cash']:>15,.2f}")
    print(f"  НДС к уплате 68.ндс{m['vat_payable']:>15,.2f}")
    print(f"  НДФЛ 68.фл Кт      {m['ndfl_payable']:>15,.2f}")
    print(f"  взносы 69 Кт       {m['contrib_payable']:>15,.2f}")
    print(f"  зарплата 70 Кт     {m['payroll_payable']:>15,.2f}")
    print(f"  прибыль 99         {m['profit_99']:>15,.2f}")
    counts = norm["row_summary"]
    print(f"Строк Эврики: {norm['row_count']}; счетов: {counts['accounts']}; "
          f"без номера: {counts['unnumbered']}; повторов номера: {len(counts['repeated'])}")
    if norm["missing_accounts"]:
        print("  нет счетов:", ", ".join(norm["missing_accounts"]))
    for w in norm["warnings"]:
        print("  !", w)
    if args.save:
        print(f"  сохранено: {out_dir / 'osv.json'}")


if __name__ == "__main__":
    main()
