"""Accrual and cash reports use separate dated registers."""
import calendar
from decimal import Decimal
from datetime import date,timedelta,timezone

MSK=timezone(timedelta(hours=3))


def dates(start,end):
    first,last=date.fromisoformat(start),date.fromisoformat(end)
    if first>last:raise ValueError("Дата окончания раньше начала")
    if last.year-first.year>10:raise ValueError("Выберите период до десяти лет")
    return first,last


def opu(book, start, end, machine):
    first,last=dates(start,end)
    if machine!="all" and machine not in book["machines"]:raise ValueError("Неизвестная машина")
    rows={}; warnings=set(); coverage=True
    cursor=first.replace(day=1)
    while cursor<=last:
        month=cursor.isoformat()[:7]
        finish=cursor.replace(day=calendar.monthrange(cursor.year,cursor.month)[1])
        lo=max(cursor,first).isoformat();hi=min(finish,last).isoformat()
        whole=lo==cursor.isoformat() and hi==finish.isoformat()
        partial_days=book["days"]
        monthly=book["months"].get(month)
        if monthly is None or (not whole and not any(d["date"].startswith(month) for d in partial_days)):
            warnings.add(month+" · нет "+("помесячной расшифровки" if whole else "проверенной разбивки часов по дням"))
            coverage=False
            cursor=finish+timedelta(days=1);continue
        fuel=[f for f in book["fuel"] if f["date"].startswith(month)]
        liters=sum(f["liters"] for f in fuel)
        unit=sum(f["net"] for f in fuel)/liters if liters>0 else None
        for code,m in monthly.items():
            if machine!="all" and machine!=code:continue
            parts=[d for d in partial_days if d["code"]==code and lo<=d["date"]<=hi]
            h=m["hours"] if whole else sum(d["hours"] for d in parts)
            revenue=m["revenue"] if whole else sum(d["revenue"] for d in parts)
            row=rows.setdefault(code,dict(code=code,name=book["machines"][code],hours=0,revenue=0,
                norm_liters=0,fuel=0,gross=0,withheld=0,insurance=0,supplement=0,repair=0,lease=0,missing=set()))
            row["hours"]+=h;row["revenue"]+=revenue
            share=1 if whole else h/m["hours"] if m["hours"] else 0
            calendar_share=(date.fromisoformat(hi)-date.fromisoformat(lo)).days+1
            norm=(7 if code in {"0610","0611"} else 5.5 if code in {"0887","3758","8236"} else None)
            if month<"2026-09":norm=None
            if norm and "2026-12"<=month<="2027-03":norm*=1.1
            if norm is not None and unit is not None:
                row["norm_liters"]+=h*norm;row["fuel"]+=h*norm*unit
            else:row["missing"].add("норма или цена ДТ")
            pay=book["payroll"].get(month,{}).get(code)
            if pay:
                for k in ("gross","withheld","insurance"):row[k]+=pay[k]*share
                if "piece_rate" in m:
                    extra=max(0,h*m["piece_rate"]-(pay["gross"]-pay["withheld"])*share)
                    row["supplement"]+=extra
                    if extra:row["missing"].add("налоги и взносы по сдельной доплате")
                else:row["missing"].add("сдельная доплата")
            else:row["missing"].add("начисленный ФОТ и взносы")
            for k in ("repair","lease"):
                if m.get(k) is None:row["missing"].add("ремонт" if k=="repair" else "стоимость аренды")
                else:row[k]+=m[k]*(share if k=="repair" else calendar_share/finish.day)
        cursor=finish+timedelta(days=1)
    for row in rows.values():
        row["margin"]=row["revenue"]-sum(row[k] for k in ("fuel","gross","insurance","supplement","repair","lease"))
        for k,v in list(row.items()):
            if isinstance(v,(float,int)):row[k]=round(v,2)
        row["missing"]=sorted(row["missing"])
    fuel_rows=[f for f in book["fuel"] if start<=f["date"]<=end and (machine=="all" or f["code"]==machine)]
    fuel_known=bool(fuel_rows)
    return dict(rows=list(rows.values()),warnings=sorted(warnings),covered=coverage,
                card_liters=round(sum(f["liters"] for f in fuel_rows),2) if fuel_known else None,
                card_net=round(sum(f["net"] for f in fuel_rows),2) if fuel_known else None)


def budget(book):
    forecast=[]
    for label,codes in (("4 машины",("0610","0611","0887","3758")),("5 машин",("0610","0611","0887","3758","8236"))):
        base=[]
        for month in ("2026-10","2026-11"):
            rows=[book["months"][month][c] for c in codes]
            base.append(dict(month=month,hours=sum(r["hours"] for r in rows),net=round(sum(r["revenue"] for r in rows),2)))
        hours=sum(r["hours"] for r in base)/2; annual=round(sum(r["net"] for r in base)*6,2)
        forecast.append(dict(label=label,base=base,hours=hours,annual_hours=hours*12,annual=annual))
    return forecast


def cash(book,start,end):
    first,last=dates(start,end);s=book["cash"]
    lo=max(start,s["start"]);hi=min(end,s["end"])
    days=sorted(({"date":d,**v} for d,v in s["days"].items() if lo<=d<=hi),key=lambda r:r["date"])
    def money(value):
        amount = Decimal(str(value))
        if not amount.is_finite() or amount != amount.quantize(Decimal("0.01")):
            raise ValueError("В выписке обнаружена некорректная сумма")
        return amount

    before = sum(money(v["income"]) - money(v["expense"])
                 for d, v in s["days"].items() if d < lo)
    income = sum(money(d["income"]) for d in days)
    expense = sum(money(d["expense"]) for d in days)
    opening = money(s["opening"]) + before
    closing = opening + income - expense
    bank_closing = money(s["closing"]) if lo <= hi and hi == s["end"] and s.get("closing") is not None else None
    delta = closing - bank_closing if bank_closing is not None else None
    return dict(bank=s["bank"], start=lo, end=hi, available=lo<=hi,
                complete=lo==start and hi==end, at=s["at"],
                opening=float(opening), closing=float(closing),
                bank_closing=float(bank_closing) if bank_closing is not None else None,
                closing_delta=float(delta) if delta is not None else None,
                income=float(income), expense=float(expense), days=days)
