"""Почта: IMAP, разбор писем и строгий фильтр шума."""
from __future__ import annotations

import datetime as dt
import email
import email.utils
import html
import imaplib
import re
from email.header import decode_header

NOISE = (
    "no-reply", "noreply", "newsletter", "unsubscribe", "рассылк", "реклам",
    "promo", "marketing", "notification", "уведомлен", "поддержк", "support@",
    "mailer", "автоматическ", "не отвечайте",
)

KEYWORDS = (
    "счет", "счёт", "договор", "акт", "упд", "требован", "налог", "ндс",
    "банк", "платеж", "платёж", "сверк", "штраф", "пен", "декларац",
    "отчет", "отчёт", "контрагент", "поставк", "оплат",
)

WHITELIST_DOMAINS = (
    "nalog.gov.ru", "sfr.gov.ru", "rosstat.gov.ru", "gov.ru", "kontur.ru",
    "diadok.ru", "alfabank.ru", "vtb.ru", "sberbank.ru", "mo.ru",
)


def _decode(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for text, encoding in decode_header(value):
        if isinstance(text, bytes):
            parts.append(text.decode(encoding or "utf-8", "replace"))
        else:
            parts.append(text)
    return "".join(parts)


def _body(message) -> str:
    text = ""
    if message.is_multipart():
        for part in message.walk():
            if "attachment" in (part.get("Content-Disposition") or ""):
                continue
            if part.get_content_type() == "text/plain":
                payload = part.get_payload(decode=True) or b""
                text = payload.decode(part.get_content_charset() or "utf-8", "replace")
                break
        if not text:
            for part in message.walk():
                if part.get_content_type() == "text/html":
                    payload = part.get_payload(decode=True) or b""
                    text = html.unescape(re.sub(r"<[^>]+>", " ", payload.decode(
                        part.get_content_charset() or "utf-8", "replace")))
                    break
    else:
        payload = message.get_payload(decode=True) or b""
        text = payload.decode(message.get_content_charset() or "utf-8", "replace")
    return re.sub(r"\s+", " ", text).strip()


def _attachments(message) -> list[str]:
    names = []
    if message.is_multipart():
        for part in message.walk():
            if "attachment" in (part.get("Content-Disposition") or ""):
                name = _decode(part.get_filename())
                if name:
                    names.append(name)
    return names


def is_noise(sender: str, subject: str) -> bool:
    low = f"{sender} {subject}".lower()
    return any(word in low for word in NOISE)


def is_important(sender: str, subject: str, attachments: list[str]) -> bool:
    domain = sender.split("@")[-1].lower().strip("> ")
    if any(domain.endswith(item) for item in WHITELIST_DOMAINS):
        return True
    if is_noise(sender, subject):
        return False
    if attachments:
        return True
    return any(word in subject.lower() for word in KEYWORDS)


def fetch(user: str, password: str, host: str = "imap.mail.ru", port: int = 993,
          limit: int = 30, days: int = 2) -> list[dict]:
    client = imaplib.IMAP4_SSL(host, port)
    try:
        client.login(user, password)
        client.select("INBOX")
        since = (dt.date.today() - dt.timedelta(days=days)).strftime("%d-%b-%Y")
        status, data = client.uid("search", None, f'(SINCE "{since}")')
        if status != "OK":
            return []
        uids = data[0].split()[-limit:]
        messages = []
        for uid in reversed(uids):
            status, payload = client.uid("fetch", uid, "(RFC822)")
            if status != "OK" or not payload or not payload[0]:
                continue
            raw = payload[0][1]
            message = email.message_from_bytes(raw)
            sender = _decode(message.get("From"))
            subject = _decode(message.get("Subject"))
            try:
                date = email.utils.parsedate_to_datetime(message.get("Date"))
                when = date.strftime("%d.%m %H:%M") if date else ""
            except (TypeError, ValueError):
                when = ""
            attach = _attachments(message)
            messages.append({
                "uid": uid.decode() if isinstance(uid, bytes) else str(uid),
                "sender": sender,
                "subject": subject or "(без темы)",
                "when": when,
                "body": _body(message)[:1500],
                "attachments": attach,
                "important": is_important(sender, subject or "", attach),
            })
        return messages
    finally:
        try:
            client.logout()
        except Exception:  # noqa: BLE001
            pass
