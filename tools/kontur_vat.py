"""Read both VAT books from the signed-in organization's quarterly dashboard."""
import json
import os
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote
from urllib.request import Request, urlopen

import cdp

BASE = "https://nds.kontur.ru/app"
COMPANY = "28419662"
LABEL = "Сверка книг покупок и продаж НДС+"


def read_books(text):
    books = {}
    for key, title in (("purchases", "Книга покупок"), ("sales", "Книга продаж")):
        block = re.search(re.escape(title) + r"\s+((?:Раздел не загружен)|(?:[\d\s]+СФ с расхождениями\s+[\d\s]+СФ без расхождений))", text)
        if not block:
            return None
        if "не загружен" in block[1]:
            books[key] = {"loaded": False}
        else:
            counts = re.findall(r"([\d\s]+)СФ", block[1])
            books[key] = dict(loaded=True, differences=int("".join(counts[0].split())),
                              matched=int("".join(counts[1].split())))
    return books


def read():
    today = datetime.now().date()
    index = today.year * 4 + (today.month - 1) // 3
    endpoint = "http://127.0.0.1:" + os.environ.get("CDP_PORT", "9333")
    with urlopen(Request(endpoint + "/json/new?" + quote(BASE, safe=""), method="PUT"), timeout=10) as r:
        tab = json.load(r)
    ws = cdp.WS(tab["webSocketDebuggerUrl"])
    periods = []
    try:
        for slot in (index, index - 1):
            year, q = divmod(slot, 4)
            q += 1
            anchor = f"#c={COMPANY}&p=y{year}q{q}&page=main"
            label = f"{q} кв. {year}"
            for _ in range(60):
                result = cdp.evaluate(ws, """(()=>{if(location.origin!=='https://nds.kontur.ru')return null;
                  const body=document.body?.innerText||'';
                  const cell=[...document.querySelectorAll('[data-tid=organizations-table-organization-name]')].find(e=>e.innerText.includes('9734027066') && e.innerText.includes('773401001'));
                  if(cell){cell.click();return null}
                  if(!body.includes('9734027066') || !body.includes('773401001'))return null;
                  if(location.hash!==%s){location.hash=%s;return null}
                  return body})()""" % (json.dumps(anchor),json.dumps(anchor)))
                if result and result.splitlines()[0].strip() == label:
                    books = read_books(result)
                    if books:
                        periods.append(dict(period=label, url=BASE+anchor, read_at=datetime.now(timezone.utc).isoformat(), **books))
                        break
                time.sleep(1)
        return dict(ok=len(periods)==2, checked_at=datetime.now(timezone.utc).isoformat(), label=LABEL, periods=periods)
    finally:
        ws.close()
        with urlopen(endpoint + "/json/close/" + tab["id"], timeout=10):
            pass
