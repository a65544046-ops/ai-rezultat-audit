#!/usr/bin/env python3
"""Холодная рассылка по Продажи/ЦЕЛИ-СТРОЙ.csv через smtp.mail.ru.

По умолчанию dry-run. Отправка: --send --limit N.
Ведёт статусы в CSV: status, sent_at. Стоп-лист: Продажи/СТОП-ЛИСТ.txt.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import smtplib
import ssl
import sys
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

ROOT = Path("<PROJECT_DIR>/ ")
CSV = ROOT / "Продажи" / "ЦЕЛИ-СТРОЙ.csv"
STOP = ROOT / "Продажи" / "СТОП-ЛИСТ.txt"
CREDS = Path(os.path.expanduser("~/Documents/deepseek-harness/default-workspace/mail/.creds.json"))
FROM_NAME = "Евгений Федотов, ООО «Результат»"
SUBJECT = "Аренда экскаватора-погрузчика с экипажем — смена 8 ч, договор, ЭДО"
BODY = """Здравствуйте!

Меня зовут Евгений, ООО «Результат» — спецтехника с экипажем для строительных объектов.

Предлагаю рассмотреть нас как подрядчика по механизации:
- экскаваторы-погрузчики JCB и погрузчики LiuGong — свои машины, свои машинисты;
- смена 8 часов, выезд на объект, работа по заявке;
- документы в срок: договор, УПД, ЭДО, безналичный расчёт;
- для регулярных объёмов — рамочный договор на 6–12 месяцев.

Если тема актуальна — ответьте на письмо или напишите, какой объём и на каком объекте планируете:
посчитаем стоимость в течение рабочего дня и при необходимости приедем на объект.

С уважением,
Евгений Федотов
ООО «Результат»
"<MAIL_ACCOUNT>" · Telegram: @rezultatdph_bot

Если предложение не по адресу — ответьте «отписаться», больше писать не будем."""


def load_creds() -> tuple[str, str]:
    c = json.loads(CREDS.read_text(encoding="utf-8"))
    return c["user"], c["password"]


def stop_list() -> set[str]:
    if not STOP.exists():
        return set()
    return {x.strip().lower() for x in STOP.read_text(encoding="utf-8").splitlines() if x.strip()}


def rows() -> list[dict]:
    with open(CSV, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save(rows_: list[dict]) -> None:
    with open(CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "site", "email", "segment", "source", "status", "sent_at"])
        w.writeheader()
        w.writerows(rows_)


def build_msg(to: str, company: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((FROM_NAME, load_creds()[0]))
    msg["Sender"] = load_creds()[0]
    msg["To"] = to
    msg["Subject"] = SUBJECT
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="mail.ru")
    msg["List-Unsubscribe"] = "<mailto:"<MAIL_ACCOUNT>"?subject=unsubscribe>"
    msg.set_content(BODY)
    return msg


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--pause", type=float, default=25.0)
    args = ap.parse_args()

    data = rows()
    blocked = stop_list()
    todo = [r for r in data if r.get("email") and not r.get("status") and r["email"].lower() not in blocked]
    print(f"в базе: {len(data)}, к отправке: {len(todo)}, лимит: {args.limit}")
    if not args.send:
        for r in todo[: args.limit]:
            print(f"  dry-run → {r['company'][:45]} <{r['email']}>")
        return 0

    user, password = load_creds()
    sent = 0
    ctx = ssl.create_default_context()
    with smtplib.SMTP_SSL("smtp.mail.ru", 465, timeout=40, context=ctx) as s:
        s.login(user, password)
        for r in todo[: args.limit]:
            msg = build_msg(r["email"], r["company"])
            try:
                s.send_message(msg)
                r["status"] = "sent"
                r["sent_at"] = time.strftime("%Y-%m-%d %H:%M")
                sent += 1
                print(f"✓ {r['email']} ({r['company'][:40]})")
            except smtplib.SMTPRecipientsRefused as exc:
                r["status"] = "bounce"
                r["sent_at"] = time.strftime("%Y-%m-%d %H:%M")
                with open(ROOT / "Продажи" / "ОШИБКИ.txt", "a", encoding="utf-8") as ef:
                    ef.write(f"{r['email']}\tSMTPRecipientsRefused\t{str(exc)[:150]}\n")
                print(f"· {r['email']}: 550 (адрес не принят)")
            except Exception as exc:
                r["status"] = "error"
                r["sent_at"] = time.strftime("%Y-%m-%d %H:%M")
                with open(ROOT / "Продажи" / "ОШИБКИ.txt", "a", encoding="utf-8") as ef:
                    ef.write(f"{r['email']}\t{str(exc)[:200]}\n")
                print(f"✗ {r['email']}: {str(exc)[:80]}")
            save(data)
            time.sleep(args.pause)
    print(f"отправлено: {sent}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
