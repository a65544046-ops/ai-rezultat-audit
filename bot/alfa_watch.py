#!/usr/bin/env python3
"""Слежение за поступлениями Альфа-Банка через открытую сессию Chromium-Gost."""
import json, os, sys, time, urllib.request, websocket
from datetime import date

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
from config import load
from store import Store
from tg import Telegram

OWNER = "<OWNER_CHAT_ID>"
CDP = "http://127.0.0.1:9333"
HEADERS = os.path.join(BASE, "data", "alfa_headers.json")
SEEN = os.path.join(BASE, "data", "alfa_seen.json")
ACCOUNT = "40702810001100038989"
ORG = "UDL3N4"
ALERT = os.path.join(BASE, "data", "alfa_alert.txt")

def page_ws():
    tabs = json.load(urllib.request.urlopen(CDP + "/json/list", timeout=5))
    tab = next((t for t in tabs if t.get("type") == "page" and "link.alfabank.ru" in t.get("url", "")), None)
    if not tab:
        raise RuntimeError("нет вкладки Альфа-Банка")
    return websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=20)

def fetch(ws, headers):
    body = {"filter": {"query": "", "period": {"fromDate": date.today().isoformat(), "toDate": date.today().isoformat()},
                       "organizationAccounts": [{"accounts": [ACCOUNT], "organizationId": ORG}], "contractors": [{}]},
            "sort": {"rules": [{"field": "DATE", "order": "DESC"}]}, "cursor": {"size": 200},
            "mergeRules": {"shouldMergeCommissionsByDay": False, "shouldMergeCharityByDay": False,
                           "shouldMergeRegistryTransactions": True}}
    expr = ("(async()=>{const r=await fetch('/statement/api/v1/searchTransactions',{method:'POST',headers:%s,body:JSON.stringify(%s)});"
            "return [r.status,await r.text()]})()") % (json.dumps(headers), json.dumps(body))
    ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": expr, "returnByValue": True, "awaitPromise": True}}))
    while True:
        msg = json.loads(ws.recv())
        if msg.get("id") == 1:
            status, text = msg["result"]["result"]["value"]
            if status != 200:
                raise PermissionError(f"API {status}")
            return json.loads(text)

def amount(doc):
    return (doc.get("amount", {}).get("rubAmount", {}).get("amount") or 0) / 100

def main():
    once = "--once" in sys.argv
    c = load(); store = Store(c.db_path); tg = Telegram(c.token, timeout=20)
    headers = json.load(open(HEADERS, encoding="utf-8"))
    seen = set(json.load(open(SEEN, encoding="utf-8"))) if os.path.exists(SEEN) else set()
    first = not os.path.exists(SEEN)
    while True:
        try:
            ws = page_ws()
            data = fetch(ws, headers); ws.close()
            if os.path.exists(ALERT): os.remove(ALERT)
            new = []
            for tx in data.get("transactions", []):
                if not tx.get("isIncoming"): continue
                doc = tx.get("document", {})
                txid = tx.get("id") or doc.get("id")
                if not txid or txid in seen: continue
                seen.add(txid)
                if first: continue
                org = (tx.get("accountFrom") or {}).get("organization") or {}
                amt = amount(doc)
                match = None
                for inv in store.open_invoices("<GROUP_CHAT_ID>"):
                    if abs(float(inv["amount"] or 0) - amt) < 0.01:
                        match = inv; break
                lines = [f"💰 <b>Поступление {doc.get('dateExecute')}</b>",
                         f"<b>+{amt:,.2f} ₽</b>".replace(",", " "),
                         f"Плательщик: {org.get('name') or '—'} · ИНН {org.get('inn') or '—'}",
                         f"Назначение: {doc.get('purpose') or '—'}"]
                if match:
                    lines.append(f"Разнесено: счёт/УПД № {match['doc_no'] or 'б/н'} · {match['supplier'] or ''}")
                else:
                    lines.append("⚠️ Автоматически не разнесено — нужна сверка")
                tg.send_message(OWNER, "\n".join(lines))
                new.append(txid)
            with open(SEEN, "w", encoding="utf-8") as f: json.dump(sorted(seen), f)
            print(f"[alfa] ok, новых: {len(new)}")
        except PermissionError as exc:
            msg = f"⚠️ Альфа: сессия истекла ({exc}). Войдите заново в Chromium-Gost."
            last = open(ALERT).read() if os.path.exists(ALERT) else ""
            if last != msg:
                tg.send_message(OWNER, msg); open(ALERT, "w").write(msg)
            print(msg)
        except Exception as exc:
            print(f"[alfa] {exc}")
        if once: break
        time.sleep(60)

if __name__ == "__main__":
    main()
