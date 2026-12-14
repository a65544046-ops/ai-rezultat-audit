"""Read this company's ENS card in a temporary authenticated Ekstern tab."""
import json
import os
import re
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import cdp
from refresh_finance import MSK, post
from urllib.request import Request, urlopen
from urllib.parse import quote

URL = "https://extern.kontur.ru/#/autoIon"
INN = "9734027066"
MONTHS = "янв фев мар апр май июн июл авг сен окт ноя дек".split()


def source_date(day, month, today):
    year = today.year
    month_num = MONTHS.index(month[:3].lower()) + 1
    if month_num > today.month:
        year -= 1
    return date(year, month_num, int(day))


def parse_card(text):
    text = re.sub(r"[^\S\n]+", " ", text.replace("−", "-"))
    match = re.search(r"РЕЗУЛЬТАТ\n9734027066 [–—-] 773401001\nОбновлено (\d+) ([а-я]+)(?: (\d{4}))?\n", text)
    if not match:
        raise ValueError("Карточка ЕНС организации ещё не загружена")
    now = datetime.now(MSK)
    as_of = source_date(match[1], match[2], now.date())
    if match[3]:
        as_of = as_of.replace(year=int(match[3]))
    if as_of > now.date():
        raise ValueError("Дата сальдо в будущем")
    card = text[match.end():]
    result = dict(inn=INN, source="Контур.Экстерн · Автосверка с ЕНС",
                  as_of=as_of.isoformat(), synced_at=now.isoformat(timespec="seconds"))
    for field, label in [("balance", "Сальдо ЕНС"), ("reserved", "Зарезервировано"),
                         ("upcoming", "Плат[её]ж в [а-я]+"), ("to_pay", "К уплате в [а-я]+")]:
        value = re.search(r"(?m)^(" + label + r")\n(-?[0-9 ]+,\d{2}) ₽$", card)
        if not value:
            raise ValueError("В карточке ЕНС отсутствует " + field)
        result[field] = float(Decimal(value[2].replace(" ", "").replace(",", ".")))
        if field == "to_pay":
            result["due_label"] = value[1]
    return result


def main():
    url = "http://127.0.0.1:9333/json/new?" + quote(URL, safe="")
    with urlopen(Request(url, method="PUT"), timeout=10) as response:
        tab = json.load(response)
    ws = cdp.WS(tab["webSocketDebuggerUrl"])
    clicked = False
    try:
        for _ in range(90):
            if not clicked:
                clicked = cdp.evaluate(ws, """(() => {
                    if(location.origin !== 'https://extern.kontur.ru') return false;
                    const rows = [...document.querySelectorAll('[data-tid^=org-row_name]')]
                      .map(x => x.closest('button')).filter(x => x && x.innerText.includes('9734027066') && x.innerText.includes('773401001'));
                    if(rows.length!==1) return false;
                    rows[0].click(); return true;
                })()""")
            if clicked:
                text = cdp.evaluate(ws, "location.origin==='https://extern.kontur.ru' ? document.body.innerText : ''")
                try:
                    report = parse_card(text)
                    break
                except ValueError:
                    pass
            time.sleep(2)
        else:
            raise SystemExit("Контур.Экстерн не предоставил карточку ЕНС")
    finally:
        ws.close()
        try:
            cdp.http_json("/json/close/" + tab["id"])
        except (OSError, ValueError):
            pass
    base = Path.home() / "Library/Application Support/airezultat-air"
    token = (Path.home() / ".config/finresultat/ingest.token").read_text().strip()
    receipt = post("ingest", token, {"files": {"ens_balance.json": report}})
    if receipt.get("ok") is not True or receipt.get("files") != ["ens_balance.json"]:
        raise SystemExit("Приём сальдо ЕНС не подтверждён")
    path = base / "ens-receipt.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(dict(report=report, receipt=receipt), ensure_ascii=False, indent=2))
    temp.replace(path)
    print(report["synced_at"], "Принято сальдо ЕНС за", report["as_of"])


if __name__ == "__main__":
    os.umask(0o077)
    main()
