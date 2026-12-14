"""Read visible accounting registers, with source periods and pagination coverage."""
import concurrent.futures
import hashlib
import json
import os
import time
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import quote

import cdp
import kontur_vat
from kontur_infoblock import INN
from refresh_finance import post

ORG = "c3647d25-7d30-4490-93a2-fe14137c35a8"
GROUPS = {
    "Зарплата и кадры": {
        "Расчёт зарплаты": "Calculations/Wages",
        "Начисления по месяцам": "IB/Documents#/documents/wages",
        "Кадровый список": "Workers/Selection",
    },
    "Покупки и продажи": {
        "Покупки": "IB/Documents#/documents/areas/purchase",
        "Продажи": "IB/Documents#/documents/areas/sale",
    },
    "Расчёты с контрагентами": {
        "Оплаты и отгрузки": "IB/ManagerialReports#/managerialReports/paymentAndShipment",
        "Долги контрагентов": "IB/ManagerialReports#/managerialReports/contractorsDebtsReport",
    },
    "Налоги": {
        "НДС": "IB/EasyTaxed#/taxAnalysis/vat",
        "Налог на прибыль": "IB/EasyTaxed#/taxAnalysis/profitTaxReport/calculation",
    },
    "Техника и затраты": {
        "Основные средства": "IB/Directories#/directories/fixedAssets",
        "Объекты затрат": "IB/Directories#/directories/costObjects",
    },
}
EXTRACT = r"""(() => {
  const text = document.body.innerText, visible=e=>e.getClientRects().length && getComputedStyle(e).display!=='none';
  const rows=[], notes=[];
  for(const table of [...document.querySelectorAll('table')].filter(visible)){
    for(const row of table.rows){
      if(!visible(row)||row.closest('table')!==table||[...row.cells].some(c=>c.querySelector('table')))continue;
      const cells=[...row.cells].map(c=>c.innerText.trim()).filter((c,i,all)=>c||i<all.length-1);
      if(!cells.some(Boolean))continue;
      if(cells.length===1&&/Скачать в Excel|В списке/.test(cells[0]))continue;
      rows.push({header:!!row.closest('thead')||!!row.querySelector('th'),cells});
    }
  }
  for(const s of text.split('\n').map(x=>x.trim())){
    if(/^(В списке|На вашем тарифе|За все время|Документов пока нет|Документ[оы]в? нет|Нет [а-я]+ за|В этом периоде|Выберите контрагента|Выберите сч[её]т|Данных нет|За (выбранный|указанный) период|[А-Яа-я]+ 20\d\d$|(?:[1-4]|I{1,3}|IV) квартал 20\d\d)/i.test(s)&&s.length<220&&!notes.includes(s))notes.push(s);
  }
  const period=text.match(/За период\s*\n(\d{2}\.\d{2}\.\d{4})\s*[—–-]\s*(\d{2}\.\d{2}\.\d{4})/);
  if(period)notes.push(period[1]+' — '+period[2]);
  return {rows,notes,title:document.title};
})()"""


def payroll_digest(rows):
    lines = sorted([" ".join(value.split()) for value in r["cells"]]
                   for r in rows if not r["header"] and len(r["cells"]) == 6)
    return hashlib.sha256(json.dumps(lines, ensure_ascii=False).encode()).hexdigest()


def label_payroll(record, payment_date, archive):
    # The calculation screen subtracts advances, not necessarily final
    # transfers booked separately. Never present it as an instruction to pay.
    rows = record["rows"]
    headers = [r["cells"] for r in rows if r["header"] and len(r["cells"]) == 6]
    if len(headers) != 1 or "К выплате" not in headers[0][4]:
        return
    headers[0][4] = "Расчёт после авансов и межрасчётных выплат, ₽"
    record["warning"] = "Перед выплатой сверьте расчёт с выпиской и счётом 70."
    if not payment_date or not archive.is_file():
        return
    try:
        proof = json.loads(archive.read_text())
        if (proof["inn"] == INN and proof["period"] == record["notes"]
                and proof["date"] == payment_date and proof["digest"] == payroll_digest(rows)
                and proof["count"] > 0 and proof["kopecks"] > 0):
            amount = f'{proof["kopecks"] / 100:,.2f}'.replace(",", " ").replace(".", ",")
            record["warning"] = (f'Альфа-Банк · {payment_date} · {proof["count"]} выплат на {amount} ₽. '
                                 'Сверено с Дт 70 Кт 51. Повторно не перечислять.')
            headers[0][4] = "Выплачено по расчёту " + payment_date + ", ₽"
    except (OSError, KeyError, ValueError, TypeError):
        pass


def capture(item):
    group, name, path = item
    base, _, anchor = path.partition("#")
    url = "https://evrika.kontur.ru/" + base + "?organizationId=" + ORG + ("#" + anchor if anchor else "")
    entry = dict(group=group, name=name, url=url)
    endpoint = "http://127.0.0.1:" + os.environ.get("CDP_PORT", "9333")
    with urlopen(Request(endpoint + "/json/new?about:blank", method="PUT"), timeout=10) as response:
        tab = json.load(response)
    ws = cdp.WS(tab["webSocketDebuggerUrl"])
    try:
        ws.call("Page.navigate", {"url": url}, timeout=30)
        time.sleep(3)
        previous = None
        for _ in range(30):
            if not cdp.evaluate(ws, "location.origin==='https://evrika.kontur.ru' && new URL(location).searchParams.get('organizationId')===" + json.dumps(ORG)):
                time.sleep(0.5)
                continue
            current = cdp.evaluate(ws, EXTRACT)
            if current == previous and current["title"] and (current["rows"] or (current["notes"] and _ >= 9)):
                all_rows = list(current["rows"])
                page = 1
                while True:
                    next_link = "Array.from(document.querySelectorAll('[data-tid=Paging__pageLink]')).find(e=>e.getClientRects().length && e.textContent.trim()==='%d')" % (page+1)
                    if not cdp.evaluate(ws, "Boolean(" + next_link + ")"):
                        break
                    cdp.evaluate(ws, "(" + next_link + ").click()")
                    for attempt in range(20):
                        time.sleep(.4)
                        following = cdp.evaluate(ws, EXTRACT)
                        if following["rows"] and following["rows"] != current["rows"]:
                            break
                    else:
                        current["notes"].append("Следующая страница не загрузилась")
                        break
                    all_rows.extend(r for r in following["rows"] if not r["header"])
                    current = following
                    page += 1
                if name == "Расчёт зарплаты":
                    clean = []
                    for r in all_rows:
                        values = [cell for cell in r["cells"] if cell]
                        if len(values) == 5:
                            values.insert(0, "Итого")
                        clean.append(dict(r, cells=values))
                    all_rows = clean
                current["rows"] = all_rows
                if name == "Расчёт зарплаты":
                    payment_date = cdp.evaluate(ws, "document.querySelector('[data-tid=ChangeDateSalary] input')?.value")
                    label_payroll(current, payment_date, Path.home() / "Library/Application Support/airezultat-air/payroll-reconciled.json")
                if page > 1:
                    current["notes"].append("Загружено страниц: " + str(page))
                return dict(entry, **current, synced_at=datetime.now(timezone.utc).isoformat())
            previous = current
            time.sleep(.7)
        return dict(entry, rows=[], notes=["В текущем представлении строки не получены. Откройте источник для выбора параметров."])
    finally:
        ws.close()
        with urlopen(endpoint + "/json/close/" + tab["id"], timeout=10):
            pass


def check_service(source, url, condition):
    endpoint = "http://127.0.0.1:" + os.environ.get("CDP_PORT", "9333")
    with urlopen(Request(endpoint + "/json/new?" + quote(url, safe=""), method="PUT"), timeout=10) as response:
        tab = json.load(response)
    ws = cdp.WS(tab["webSocketDebuggerUrl"])
    try:
        for _ in range(35):
            if cdp.evaluate(ws, condition):
                return dict(ok=True, checked_at=datetime.now(timezone.utc).isoformat(), label=source)
            time.sleep(1)
        return dict(ok=False, checked_at=datetime.now(timezone.utc).isoformat(), label=source)
    finally:
        ws.close()
        with urlopen(endpoint + "/json/close/" + tab["id"], timeout=10):
            pass


def service_readings():
    specs = {
        "diadok": ("Входящие документы Диадока",
                   "https://diadoc.kontur.ru/d929afe1-3309-40f6-b3c1-8d7b0be0d489/Folder/Inbox",
                   """location.origin==='https://diadoc.kontur.ru' && location.pathname.startsWith('/d929afe1-3309-40f6-b3c1-8d7b0be0d489/') &&
                      document.body.innerText.includes('РЕЗУЛЬТАТ') && document.body.innerText.includes('Входящие документы') &&
                      /Требуется подпись|Требуется подписать|Подписан|Счет-фактура|УПД|Нет документов/i.test(document.body.innerText)"""),
    }
    readings = {}
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        for key, job in [(k, pool.submit(check_service, *v)) for k, v in specs.items()]:
            try:
                readings[key] = job.result()
            except (OSError, ValueError, RuntimeError):
                readings[key] = dict(ok=False, checked_at=datetime.now(timezone.utc).isoformat(), label=specs[key][0])
    try:
        readings["ndsplus"] = kontur_vat.read()
    except (OSError, ValueError, RuntimeError):
        readings["ndsplus"] = dict(ok=False, label=kontur_vat.LABEL, checked_at=datetime.now(timezone.utc).isoformat())
    return readings


def main():
    entries = [(group, name, path) for group, pages in GROUPS.items() for name, path in pages.items()]
    path = Path.home() / "Library/Application Support/airezultat-air/evrika-sections.json"
    old = {s["name"]: s for s in json.loads(path.read_text())["sections"]} if path.exists() else {}
    sections = []
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        for entry, future in [(entry, pool.submit(capture, entry)) for entry in entries]:
            try:
                record = future.result()
            except (ValueError, OSError, RuntimeError) as error:
                group, name, route = entry
                base, _, anchor = route.partition("#")
                record = dict(group=group, name=name, url="https://evrika.kontur.ru/" + base + "?organizationId=" + ORG + ("#" + anchor if anchor else ""),
                              rows=[], notes=["Источник временно недоступен (" + type(error).__name__ + ")"])

            if not record.get("synced_at") and old.get(entry[1], {}).get("synced_at"):
                record = dict(old[entry[1]], warning="Последняя попытка не получила данные, показан предыдущий снимок.")
            sections.append(record)
    if not any(s.get("rows") and not s.get("warning") for s in sections):
        raise RuntimeError("Ни один регистр не прочитан")
    result = dict(inn=INN, synced_at=datetime.now(timezone.utc).isoformat(), sections=sections, service_readings=service_readings())
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        json.dump(result, f, ensure_ascii=False)
    os.replace(f.name, path)
    if "--push" in sys.argv:
        token = (Path.home() / ".config/finresultat/ingest.token").read_text().strip()
        receipt = post("ingest", token, {"files": {"evrika-sections.json": result}})
        if not receipt.get("ok") or receipt["files"] != ["evrika-sections.json"]:
            raise RuntimeError("Приём регистров не подтверждён")
    print(len(sections), "разделов,", sum(bool(s.get("rows")) for s in sections), "с таблицами")


if __name__ == "__main__":
    main()
