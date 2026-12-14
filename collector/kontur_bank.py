#!/usr/bin/env python3
"""Живые банковские операции из Контур.Эврики через открытую сессию браузера.

Только чтение. Ничего не подписывает и не отправляет в банк.
Нужна открытая сессия Эврики в браузере DSH-Kontur-Browser (CDP 9224).

Запуск:
    python3 Дашборд/collector/kontur_bank.py
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import cdp  # noqa: E402

DEFAULT_ORG = "c3647d25-7d30-4490-93a2-fe14137c35a8"
EVRIKA_BANK = "https://evrika.kontur.ru/IB/Documents?organizationId={org}#/documents/areas/bank"
OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "live"


def num(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def new_tab(url: str = "about:blank") -> dict:
    req = urllib.request.Request(
        "http://127.0.0.1:" + os.environ.get("FIN_CDP_PORT", "9224") + "/json/new?" + urllib.parse.quote(url, safe=":/?#=&%"),
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def ensure_evrika(org: str) -> None:
    try:
        cdp.pick_target("evrika")
        return
    except SystemExit:
        pass
    tab = new_tab("about:blank")
    ws = cdp.WS(tab["webSocketDebuggerUrl"])
    try:
        ws.call("Page.enable")
        ws.call("Page.navigate", {"url": EVRIKA_BANK.format(org=org)})
        time.sleep(6)
    finally:
        ws.close()


def fetch_page(org: str, period_from: str, period_to: str, offset: int, limit: int) -> dict:
    body = {
        "prefixQuery": None,
        "periodFrom": period_from,
        "periodTo": period_to,
        "documentDate": None,
        "documentCategories": None,
        "documentTypes": json.loads(Path(__file__).with_name("bank_document_types.json").read_text()),
        "excludeDocumentTypes": ["InAdvanceRefundInvoice", "OutAdvanceRefundInvoice"],
        "offset": offset,
        "limit": limit,
    }
    ws, target = cdp.connect("evrika")
    try:
        expr = """
        (async () => {
          const org = %s;
          const body = %s;
          const r = await fetch('/Api/Documents/Filter?organizationId=' + encodeURIComponent(org), {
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
        data = cdp.evaluate(ws, expr, await_promise=True)
        if not isinstance(data, dict) or data.get("__error"):
            raise RuntimeError(f"Bank API error: {data}")
        return {"data": data, "url": target.get("url", "")}
    finally:
        ws.close()


def iso_date(value: str) -> str:
    try:
        return datetime.strptime(value, "%d.%m.%Y").date().isoformat()
    except (TypeError, ValueError):
        return ""


def normalize(item: dict) -> dict:
    incoming = num(item.get("incomingSum"))
    outgoing = num(item.get("outgoingSum"))
    direction = "in" if incoming else "out" if outgoing else ""
    return {
        "id": item.get("id"),
        "date": iso_date(item.get("documentDate") or ""),
        "date_raw": item.get("documentDate"),
        "number": item.get("number"),
        "counterparty": item.get("counterparty") or "",
        "sum": num(item.get("sum")),
        "income": incoming,
        "outcome": outgoing,
        "direction": direction,
        "purpose": item.get("paymentDetails") or "",
        "operation": item.get("operationCaption") or item.get("caption") or "",
        "document_type": item.get("documentType") or "",
        "document_category": item.get("documentCategory") or "",
        "account_id": item.get("bankAccountId") or "",
        "entries": item.get("entries") or [],
        "is_draft": bool(item.get("isDraft")),
    }


def read_exchange(org):
    if org != DEFAULT_ORG:
        return {}
    # Account identifiers from the organization's bank-account directory.
    accounts = {"alfa": "0f0a6706-3270-407d-809f-1c048483053c", "vtb": "9ba03d03-ab25-4b98-85a4-0266c7542251"}
    ws, _ = cdp.connect("evrika")
    try:
        return cdp.evaluate(ws, """(async()=>{
          const suffix='?organizationId='+%s, read=async path=>{
            const r=await fetch(path+suffix,{headers:{'Application-Identity':'Evrika.Front.ReactUI'}});
            if(!r.ok)throw Error('HTTP '+r.status);return r.json();
          };
          const status=await read('/Api/BankIntegration/Get'), banks={};
          for(const [key,id] of Object.entries(%s)){
            const config=await read('/api/bank-accounts/'+id+'/integration/summary');
            const link=status.bankAccounts.find(b=>b.id===id && b.integrationId===config.integrationId);
            banks[key]={enabled:Boolean(link && config.status===2), last_sync:link?.lastUpdate||null,
              problem:!!(config.errorType || config.problemsInfo || link?.currentProblem), start:config.integrationStartDate};
          }
          return {banks,awaiting_import:status.importCount,checked_at:new Date().toISOString()};
        })()""" % (json.dumps(org),json.dumps(accounts)))
    finally:
        ws.close()


def fetch_operations(org: str, days: int = 120) -> dict:
    ensure_evrika(org)
    now = datetime.now()
    since = now - timedelta(days=days)
    period_from = since.strftime("%Y-%m-%dT00:00:00")
    period_to = now.strftime("%Y-%m-%dT23:59:59")
    items: list[dict] = []
    total = None
    offset = 0
    limit = 100
    source_url = ""
    while True:
        page = fetch_page(org, period_from, period_to, offset, limit)
        data = page["data"]
        source_url = source_url or page.get("url", "")
        chunk = data.get("items") or []
        items.extend(chunk)
        if total is None:
            total = int(data.get("filteredCount") or len(items))
        if not chunk or len(items) >= total:
            break
        offset += limit
        if offset > 5000:
            break
    if total != len(items):
        raise ValueError("Эврика вернула неполный список документов")
    try:
        exchange = read_exchange(org)
    except (OSError, RuntimeError, ValueError):
        exchange = {}
    normalized = [normalize(x) for x in items]
    outgoing = [x for x in normalized if x.get("direction") == "out"]
    return {
        "source": "evrika.bank",
        "exchange": exchange,
        "org_id": org,
        "source_url": source_url,
        "synced_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "period": {"from": period_from, "to": period_to, "days": days},
        "count": len(normalized),
        "outgoing_count": len(outgoing),
        "outgoing_sum": round(sum(num(x.get("outcome")) for x in outgoing), 2),
        "items": normalized,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--org", default=DEFAULT_ORG)
    parser.add_argument("--days", type=int, default=120)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--no-save", dest="save", action="store_false")
    parser.add_argument("--out-dir", default=os.environ.get("FIN_DATA_DIR", str(OUT_DIR)))
    args = parser.parse_args()

    result = fetch_operations(args.org, args.days)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.save:
        (out_dir / "bank_operations.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if args.json:
        print(json.dumps({k: v for k, v in result.items() if k != "items"}, ensure_ascii=False, indent=2))
        print("items:", len(result["items"]))
    else:
        print(f"Банк: {result['count']} операций, исходящих {result['outgoing_count']}, "
              f"сумма {result['outgoing_sum']:.2f} ₽")
        print(f"Сохранено: {out_dir / 'bank_operations.json'}")


if __name__ == "__main__":
    main()
