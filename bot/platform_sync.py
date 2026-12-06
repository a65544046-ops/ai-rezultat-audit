"""Пуш счетов и оплат бота в казначейство платформы (airezultat.ru).

Идемпотентность обеспечивает платформа по ключу note = bot:inv:<id>.
Адрес и токен берутся из .env рядом с bot.py (PLATFORM_URL, PLATFORM_INGEST_TOKEN).
"""
from __future__ import annotations

import json
import os
import threading
import urllib.request

_DIR = os.path.dirname(os.path.abspath(__file__))
_ENV_PATH = os.path.join(_DIR, ".env")
_env_cache: dict[str, str] = {}


def _env() -> dict[str, str]:
    if _env_cache:
        return _env_cache
    data: dict[str, str] = {}
    try:
        with open(_ENV_PATH, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    data[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        pass
    _env_cache.update(data)
    return _env_cache


def _item(invoice) -> dict | None:
    row = dict(invoice)
    status = str(row.get("status") or "pending").strip()
    if status in ("approved", ""):
        platform_status = "pending"
    elif status in ("rejected", "cancelled"):
        platform_status = "cancelled"
    elif status == "paid":
        platform_status = "paid"
    else:
        platform_status = "pending"
    amount = float(row.get("amount") or 0)
    if amount <= 0:
        return None
    supplier = (row.get("supplier") or "").strip()
    if not supplier or supplier.lower() in {"уточнить", "none", "null"}:
        supplier = "Контрагент не распознан (счёт id %s)" % row.get("id")
    created = str(row.get("created_at") or "")[:10]
    return {
        "note": "bot:inv:%s" % row.get("id"),
        "external_id": "inv:%s" % row.get("id"),
        "counterparty": supplier[:200],
        "inn": str(row.get("inn") or "")[:20],
        "amount": round(amount, 2),
        "purpose": (row.get("subject") or "").strip()[:2000],
        "project": (row.get("project") or "")[:200],
        "expense_article": (row.get("article") or "")[:200],
        "invoice_number": str(row.get("doc_no") or "")[:80],
        "bank_bic": str(row.get("bik") or "")[:9],
        "bank_account": str(row.get("bank_account") or "")[:20],
        "bank_name": str(row.get("bank_name") or "")[:200],
        "request_date": created,
        "due_date": "",
        "status": platform_status,
        "paid_at": created if platform_status == "paid" else "",
        "paid_amount": round(amount, 2) if platform_status == "paid" else None,
    }


def push(invoice) -> None:
    """Отправить счёт в казначейство платформы (в фоне, ошибки только в лог)."""
    try:
        item = _item(invoice)
    except Exception:
        return
    if not item:
        return
    env = _env()
    url = env.get("PLATFORM_URL", "").strip()
    token = env.get("PLATFORM_INGEST_TOKEN", "").strip()
    if not url or not token:
        return
    threading.Thread(target=_send, args=(url, token, item), daemon=True).start()


def _send(url: str, token: str, item: dict) -> None:
    try:
        body = json.dumps({"items": [item], "source": "telegram-bot"}, ensure_ascii=False).encode()
        req = urllib.request.Request(
            url.rstrip("/") + "/api/treasury/ingest",
            data=body,
            headers={"Content-Type": "application/json", "X-Ingest-Token": token},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            resp.read()
    except Exception as exc:  # noqa: BLE001 - фон, не ломаем бота
        print(f"[platform] push invoice {item.get('note')}: {exc}")


def upload_invoice(invoice, path: str) -> None:
    """Прикрепить исходный файл счёта к заявке в казначействе платформы (в фоне)."""
    try:
        note = "bot:inv:%s" % dict(invoice).get("id")
        if not note or not path:
            return
    except Exception:
        return
    env = _env()
    url = env.get("PLATFORM_URL", "").strip()
    token = env.get("PLATFORM_INGEST_TOKEN", "").strip()
    if not url or not token:
        return
    threading.Thread(target=_upload, args=(url, token, note, path), daemon=True).start()


def _upload(url: str, token: str, note: str, path: str) -> None:
    """multipart/form-data без внешних зависимостей."""
    try:
        import mimetypes
        import uuid
        name = os.path.basename(path)
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        with open(path, "rb") as fh:
            content = fh.read()
        boundary = "----rezultat" + uuid.uuid4().hex
        parts = [
            ("--%s\r\n" % boundary).encode(),
            ('Content-Disposition: form-data; name="note"\r\n\r\n%s\r\n' % note).encode(),
            ("--%s\r\n" % boundary).encode(),
            ('Content-Disposition: form-data; name="file"; filename="%s"\r\n' % name).encode(),
            ("Content-Type: %s\r\n\r\n" % ctype).encode(),
            content,
            ("\r\n--%s--\r\n" % boundary).encode(),
        ]
        body = b"".join(parts)
        req = urllib.request.Request(
            url.rstrip("/") + "/api/treasury/invoice-upload",
            data=body,
            headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary, "X-Ingest-Token": token},
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            resp.read()
    except Exception as exc:  # noqa: BLE001
        print(f"[platform] upload invoice {note}: {exc}")
