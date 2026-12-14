"""Build management reporting inputs from issued UPDs, waybills, payroll and bank postings."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

ROOT = Path.home() / "ai-rezultat"
WORK = ROOT / "Работа"
AIR = Path.home() / "Library/Application Support/airezultat-air"
NAMES = {"0610":"JCB 0610","0611":"JCB 0611","0887":"LiuGong 0887","3758":"LiuGong 3758",
         "8236":"LiuGong РСК 8236","5462":"Bobcat 5462","0445":"JCB 0445"}
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def read(path):
    return json.loads(path.read_text())


def dec(value):
    return Decimal("".join(str(value).split()).replace(",", "."))


def cents(value):
    return float(dec(value).quantize(Decimal(".01"),rounding=ROUND_HALF_UP))


def revenue():
    audit = read(WORK/"2026-12-03/АУДИТ-ДОХОДЫ-ДАННЫЕ.json")
    result = {}
    for doc in audit["upd"]:
        if doc["isDraft"]:
            continue
        machine_text = doc["machines"].replace("Bobcat", "5462")
        parts = re.findall(r"(\b\d{4}) (\d+) ч", machine_text)
        if not parts:
            code = next(k for k in NAMES if k in machine_text)
            parts = [(code,doc["hours"])]
        if sum(int(h) for _,h in parts)!=doc["hours"]:
            raise ValueError("Часы расшифровки УПД не сходятся")
        # Group UPDs have separate customer tariffs for JCB and LiuGong.
        gross = [(k,int(h),int(h)*(3400 if k.startswith("06") else 2400)) for k,h in parts]
        if len(parts)>1 and sum(v for _,_,v in gross)!=doc["sum"]:
            raise ValueError("Тарифы строк расходятся с суммой УПД")
        remaining=dec(doc["withoutVat"])
        month=result.setdefault(doc["date"][:7],{})
        for i,(code,h,v) in enumerate(gross):
            net=remaining if i==len(gross)-1 else dec(cents(dec(doc["withoutVat"])*v/dec(doc["sum"])))
            remaining-=net
            row=month.setdefault(code,dict(hours=0,revenue=0,documents=[]))
            row["hours"]+=h
            row["revenue"]=cents(dec(row["revenue"])+net)
            row["documents"].append(doc["num"])
    return result


def workdays():
    rows=[]
    folder=WORK/"2026-12-03/ПУТЕВЫЕ-ЭСМ-2-ФОРМА"
    acts=read(WORK/"2026-12-03/ЭСМ-7-ФОРМА/СБОРКА-ДАННЫЕ.json")
    for file in sorted(folder.glob("*.docx")):
        code=next(k for k in NAMES if k in file.name)
        act=next(a for a in acts if code in a["file"] and ("Белый" in a["file"])==("Белый" in file.name))
        with ZipFile(file) as doc:
            xml=ET.fromstring(doc.read("word/document.xml"))
        for tr in xml.iter(W+"tr"):
            cells=["".join(c.itertext()).strip() for c in tr.findall(W+"tc")]
            if len(cells)!=18 or not re.fullmatch(r"\d{2}\.11",cells[0]) or not cells[6].isdigit():
                continue
            hrs=int(cells[6])
            if hrs:
                rows.append(dict(date="2026-11-"+cells[0][:2],code=code,hours=hrs,
                                 revenue=cents(dec(act["net"])*hrs/act["hours"])))
    return rows


def payroll():
    result={}
    source=read(AIR/"evrika-sections.json")
    for section in source["sections"]:
        if section["name"]!="Расчёт зарплаты":continue
        names="январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь".split()
        words=" ".join(section["notes"]).lower().split()
        if len(words)!=2 or words[0] not in names or not re.fullmatch(r"\d{4}",words[1]):continue
        month=f"{words[1]}-{names.index(words[0])+1:02d}"
        result[month]={}
        for r in section["rows"]:
            c=r["cells"]
            if len(c)==1:code=next((k for k in NAMES if k in c[0]),"office" if "Управление" in c[0] else "unallocated")
            elif len(c)==6 and not r.get("header") and c[0]!="Итого":
                target=result[month].setdefault(code,dict(gross=0,withheld=0,insurance=0))
                for field,i in (("gross",1),("withheld",2),("insurance",5)):
                    target[field]=cents(dec(target[field])+dec(c[i]))
    return result


def statement():
    account_number = read(AIR/"bank-accounts.json")["alfa"]
    reports = []
    for folder in sorted(WORK.glob("????-??-??")):
        for file in sorted(folder.glob("*.txt")):
            if "выписка" not in file.name.lower():
                continue
            data = file.read_bytes()
            try:
                raw = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                raw = data.decode("cp1251")
            if not raw.startswith("1CClientBankExchange"):
                continue
            report = parse_statement(raw.replace("\r",""), account_number)
            if report:
                reports.append(report)
    return merge_statements(reports)


def merge_statements(reports):
    if not reports:
        raise ValueError("Нет выписок по расчётному счёту Альфы")
    reports.sort(key=lambda r: (r["start"], r["end"], r["at"]))
    merged = dict(reports[0], days=dict(reports[0]["days"]))
    zero = {"income": 0, "expense": 0}
    for report in reports[1:]:
        start, end = report["start"], merged["end"]
        if date.fromisoformat(start) > date.fromisoformat(end) + timedelta(days=1):
            raise ValueError(f"Пропуск между выписками: {end} — {start}")
        opening = dec(merged["opening"]) + sum(dec(v["income"]) - dec(v["expense"])
                                               for d,v in merged["days"].items() if d < start)
        if opening != dec(report["opening"]):
            raise ValueError(f"Разные входящие остатки выписок на {start}")
        for day in merged["days"].keys() | report["days"].keys():
            if start <= day <= min(end, report["end"]):
                if merged["days"].get(day, zero) != report["days"].get(day, zero):
                    raise ValueError(f"Обороты пересекающихся выписок расходятся за {day}")
        merged["days"].update(report["days"])
        if report["end"] >= end:
            merged.update(end=report["end"], closing=report["closing"],
                          at=max(merged["at"], report["at"]) if report["end"] == end else report["at"])
    return merged


def parse_statement(raw, account_number):
    fields=lambda text: dict(l.split("=",1) for l in text.splitlines() if "=" in l)
    header=fields(raw.split("СекцияРасчСчет")[0])
    account=fields(raw.split("СекцияРасчСчет")[1].split("КонецРасчСчет")[0])
    if raw.count("СекцияРасчСчет") != 1:
        if account_number in raw:
            raise ValueError("Требуется выписка по одному расчётному счёту")
        return None
    if account["РасчСчет"] != account_number:
        return None
    days=defaultdict(lambda:dict(income=Decimal(0),expense=Decimal(0)))
    def iso(s):return datetime.strptime(s,"%d.%m.%Y").date().isoformat()
    for section in raw.split("СекцияДокумент=")[1:]:
        r=fields(section.split("КонецДокумента")[0])
        for party,date_key,column in (("ПлательщикСчет","ДатаСписано","expense"),("ПолучательСчет","ДатаПоступило","income")):
            if r.get(party)==account["РасчСчет"] and r.get(date_key):
                days[iso(r[date_key])][column]+=dec(r["Сумма"])
    opening,closing=map(dec,(account["НачальныйОстаток"],account["КонечныйОстаток"]))
    if not all(iso(account["ДатаНачала"]) <= day <= iso(account["ДатаКонца"]) for day in days):
        raise ValueError("Дата движения вне периода выписки")
    for col,key in (("income","ВсегоПоступило"),("expense","ВсегоСписано")):
        if sum(d[col] for d in days.values())!=dec(account[key]):raise ValueError("Обороты банка не сходятся")
    if opening+dec(account["ВсегоПоступило"])-dec(account["ВсегоСписано"])!=closing:raise ValueError("Баланс выписки не сходится")
    return dict(bank="Альфа-Банк",start=iso(account["ДатаНачала"]),end=iso(account["ДатаКонца"]),
                at=iso(header["ДатаСоздания"])+"T"+header["ВремяСоздания"]+"+03:00",opening=float(opening),
                closing=float(closing),days={d:{k:float(v) for k,v in row.items()} for d,row in days.items()})


def journal():
    import cdp
    stamp=datetime.now().astimezone()
    ws,_=cdp.connect("evrika")
    try:
        expr="""(async()=>{const dates={}, ids=new Set();let offset=0,count;
          do {
            const r=await fetch('/Api/Analysis/GetEntriesJournal?organizationId=c3647d25-7d30-4490-93a2-fe14137c35a8',{
              method:'PUT',headers:{'Content-Type':'application/json','Application-Identity':'Evrika.Front.ReactUI'},
              body:JSON.stringify({periodFrom:'2026-01-01T00:00:00',periodTo:%s,accounts:null,offset,limit:250})});
            if(!r.ok)throw Error('HTTP '+r.status);
            const page=await r.json();
            if(!Array.isArray(page.documents)||!Number.isInteger(page.totalCount))throw Error('Формат журнала');
            count=page.totalCount;
            for(const doc of page.documents){
              if(ids.has(doc.id))throw Error('Повтор документа');ids.add(doc.id);
              for(const e of doc.entries){
                const dt=e.debit.accountNumber,ct=e.credit.accountNumber,day=e.entryDateTime.slice(0,10);
                const row=dates[day] ||= {sales:0,vat:0,production:0,office:0,other:0};
                const costs=['20','23','25','26','44'],d=dt.split('.')[0],c=ct.split('.')[0];
                const v=Math.round(e.value.sum*100);
                if(ct==='90.01' && d!=='90')row.sales+=v;
                if(dt==='90.03' && c==='68')row.vat+=v;
                if(costs.includes(d)&&!costs.includes(c)&&c!=='02')
                  row[['26','44'].includes(d)?'office':'production']+=v;
                if(dt==='91.02' && !['02','91','99'].includes(c))row.other+=v;
              }
            }
            if(!page.documents.length && offset<count)throw Error('Неполный журнал');
            offset+=page.documents.length;
          }while(offset<count);
          if(ids.size!==count)throw Error('Изменился журнал');
          return {days:dates,documents:count};
        })()""" % json.dumps(stamp.date().isoformat()+"T23:59:59")
        result=cdp.evaluate(ws,expr,await_promise=True)
        if not isinstance(result,dict) or "days" not in result:raise ValueError("Журнал проводок не получен")
        result.update(through=stamp.date().isoformat(),checked_at=stamp.isoformat(timespec="seconds"))
        return result
    finally:
        ws.close()


def build():
    months=revenue()
    for p in sorted((ROOT/"Дашборд/data").glob("upravlenka-????-??.json")):
        month=p.stem[-7:]
        for m in read(p)["machines"]:
            code=m["plate"].split()[0]
            if code not in months.get(month,{}):continue
            cost=months[month][code]
            cost["repair"]=m["repair"]
            cost["lease"]=None if "не согласован" in m["ownership_kind"] else (0 if "амортизац" in m["ownership_kind"] else m["ownership"])
            cost["piece_rate"]=750 if code.startswith("06") else 600
    fuel=read(WORK/"2026-12-01/ТОПЛИВО/data/summary.json")
    rows=[dict(date=r["iso"][:10],net=r["net"],liters=r["volume"],code="0610" if r["card"].endswith("0019") else None)
          for r in fuel["rows"] if r["fuel_class"]=="ДТ"]
    pay_cache=AIR/"report-payroll-months.json"
    stored=read(pay_cache) if pay_cache.exists() else {}
    stored.update(payroll())
    tmp=pay_cache.with_suffix(".tmp");tmp.write_text(json.dumps(stored));tmp.replace(pay_cache)
    return dict(machines=NAMES,months=months,days=workdays(),fuel=rows,payroll=stored,cash=statement(),journal=journal())


def sync(token):
    import hashlib
    from refresh_finance import post
    body=build()
    digest=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
    marker=AIR/"management-reports.sha256"
    if marker.exists() and marker.read_text()==digest:return
    result=post("ingest",token,{"files":{"management-reports.json":body}})
    if not result.get("ok") or result.get("files")!=["management-reports.json"]:raise ValueError("Нет подтверждения приёма")
    marker.write_text(digest)
