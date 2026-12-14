#!/usr/bin/env python3
"""Проверка ответов на холодную рассылку через IMAP mail.ru.

Собирает письма от адресов из Продажи/ЦЕЛИ-СТРОЙ.csv, классифицирует и пишет
в Продажи/ОТВЕТЫ.md + обновляет статусы в CSV.
"""
from __future__ import annotations

import argparse
import csv
import email
import imaplib
import json
import os
import re
import ssl
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from pathlib import Path

ROOT = Path("<PROJECT_DIR>/ ")
CSV = ROOT / "Продажи" / "ЦЕЛИ-СТРОЙ.csv"
OUT = ROOT / "Продажи" / "ОТВЕТЫ.md"
STOP = ROOT / "Продажи" / "СТОП-ЛИСТ.txt"
ERRORS = ROOT / "Продажи" / "ОШИБКИ.txt"
CREDS = Path(os.path.expanduser("~/Documents/deepseek-harness/default-workspace/mail/.creds.json"))
HOST = "imap.mail.ru"

INTEREST = re.compile(r"(интерес|актуальн|пришлите|пришли|КП|рассчит|посчита|стоимост|нужен|требуется|заявк|звон|позвон|обсудим|давайте)", re.I)
REFUSE = re.compile(r"(не интерес|не актуальн|отказ|не нужно|спасибо, не|не требуется)", re.I)
UNSUB = re.compile(r"(отпис|не пишите|unsubscribe)", re.I)


def decode(value: str) -> str:
    out = []
    for part, enc in decode_header(value or ""):
        if isinstance(part, bytes):
            try:
                out.append(part.decode(enc or "utf-8", "ignore"))
            except Exception:
                out.append(part.decode("utf-8", "ignore"))
        else:
            out.append(part)
    return "".join(out)


def body_text(msg) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                try:
                    return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
                except Exception:
                    continue
        return ""
    try:
        return msg.get_payload(decode=True).decode(msg.get_content_charset() or "utf-8", "ignore")
    except Exception:
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(description="Проверка ответов на холодную рассылку")
    ap.add_argument("--days", type=int, default=7,
                    help="глубина поиска писем, дней назад (по умолчанию 7 — чтобы не терять ответы за выходные)")
    ap.add_argument("--since", help="начало поиска в формате IMAP, напр. 28-Nov-2026 (перекрывает --days)")
    args = ap.parse_args()
    since = args.since or (datetime.now() - timedelta(days=args.days)).strftime("%d-%b-%Y")

    creds = json.loads(CREDS.read_text(encoding="utf-8"))
    with open(CSV, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    by_mail = {r["email"].lower(): r for r in rows if r.get("email")}
    sent = {r["email"].lower() for r in rows if r.get("status") == "sent"}

    ctx = ssl.create_default_context()
    found = []
    undelivered = {}
    try:
        conn = imaplib.IMAP4_SSL(HOST, 993, ssl_context=ctx)
    except OSError as exc:
        print(f"ЗАБЛОКИРОВАНО: нет соединения с {HOST}:993 — {exc}. Ничего не изменено.")
        return 4
    with conn as imap:
        try:
            imap.login(creds["user"], creds["password"])
        except imaplib.IMAP4.error as exc:
            text = str(exc)
            low = text.lower()
            if "parol prilozheniya" in low or "application password" in low:
                print("НЕ ПРОВЕРЕНО: mail.ru требует пароль приложения для внешних клиентов "
                      "(SMTP/IMAP). Ничего не изменено, ОТВЕТЫ.md не тронут.")
                print("  Владельцу: создать пароль для внешних приложений — "
                      "https://help.mail.ru/mail/security/protection/external")
                print(f"  Ответ сервера: {text[:180]}")
            else:
                print(f"НЕ ПРОВЕРЕНО: не удалось войти в IMAP — {text[:200]}")
            return 3
        imap.select("INBOX")
        typ, data = imap.search(None, "SINCE", since)
        ids = (data[0] or b"").split()
        for num in ids[-300:]:
            typ, msg_data = imap.fetch(num, "(RFC822)")
            if typ != "OK" or not msg_data or not msg_data[0]:
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            frm = decode(msg.get("From", ""))
            addr = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", frm)
            if not addr:
                continue
            addr = addr.group(0).lower()
            if "mailer-daemon" in frm.lower() or "postmaster" in frm.lower():
                # асинхронный отказ: письмо принято сервером, но адрес не существует
                for failed in re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
                                         body_text(msg)):
                    failed = failed.lower()
                    if failed in by_mail and failed not in undelivered:
                        undelivered[failed] = decode(msg.get("Subject", ""))
                continue
            if addr not in by_mail and addr not in sent:
                continue
            subj = decode(msg.get("Subject", ""))
            text = body_text(msg)[:3000]
            blob = subj + " " + text
            if UNSUB.search(blob):
                kind = "отписка"
            elif REFUSE.search(blob):
                kind = "отказ"
            elif INTEREST.search(blob):
                kind = "интерес"
            else:
                kind = "прочее"
            found.append({"email": addr, "company": by_mail.get(addr, {}).get("company", ""),
                          "subject": subj, "kind": kind, "text": text[:600]})
            if kind in {"интерес", "отказ", "отписка"} and addr in by_mail:
                by_mail[addr]["status"] = {"интерес": "reply_interest", "отказ": "reply_no", "отписка": "unsub"}[kind]

    # асинхронные отказы → статус bounce (только там, где ещё нет ответа)
    bounced = []
    for addr, subj in undelivered.items():
        row = by_mail.get(addr)
        if not row or row.get("status") in {"reply_interest", "reply_no", "unsub"}:
            continue
        if row.get("status") != "bounce":
            row["status"] = "bounce"
            bounced.append(addr)

    with open(CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["company", "site", "email", "segment", "source", "status", "sent_at"])
        w.writeheader()
        w.writerows(rows)

    if bounced:
        known = ERRORS.read_text(encoding="utf-8") if ERRORS.exists() else ""
        with open(ERRORS, "a", encoding="utf-8") as ef:
            for addr in bounced:
                if addr not in known:
                    ef.write(f"{addr}\tасинхронный отказ (mailer-daemon)\t{undelivered[addr][:150]}\n")

    unsub = [x["email"] for x in found if x["kind"] == "отписка"]
    if unsub:
        existing = set()
        if STOP.exists():
            existing = {x.strip().lower() for x in STOP.read_text(encoding="utf-8").splitlines() if x.strip()}
        STOP.write_text("\n".join(sorted(existing | set(unsub))) + "\n", encoding="utf-8")

    lines = [f"# Ответы на рассылку — {datetime.now(timezone.utc).strftime('%d.%m.%Y %H:%M')} UTC", "",
             f"Окно поиска: письма в INBOX с {since} (глубина {args.days} дн.).", ""]
    if not found:
        lines.append("Ответов пока нет." + (f" Новых отказов доставки: {len(bounced)}." if bounced else ""))
    for x in found:
        lines += [f"## {x['kind'].upper()}: {x['company']} <{x['email']}>", f"**Тема:** {x['subject']}", "",
                  "```", x["text"].strip()[:500], "```", ""]
    if bounced:
        lines += ["## Отказы доставки (асинхронные bounce, mailer-daemon)", ""]
        lines += [f"- <{a}> — {undelivered[a][:80]}" for a in bounced]
        lines.append("")
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"ответов: {len(found)} | интерес: {sum(1 for x in found if x['kind']=='интерес')} | "
          f"отказ: {sum(1 for x in found if x['kind']=='отказ')} | отписка: {len(unsub)} | "
          f"новых bounce: {len(bounced)} | окно с {since}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
