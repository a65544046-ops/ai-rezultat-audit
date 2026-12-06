"""Выгрузка счетов: CSV в папку проекта и Google Sheets через Apps Script."""
from __future__ import annotations

import csv
import json
import os
import urllib.error
import urllib.request

HEADERS = ["ID", "Создан", "Поставщик", "ИНН", "Счёт №", "Дата счёта", "Сумма", "НДС",
           "Проект", "Статья", "Статус", "Решение", "Когда", "Комментарий"]

STATUS_RU = {"pending": "на согласовании", "approved": "согласован", "rejected": "отклонён"}


def row_for(invoice) -> list:
    return [
        invoice["id"],
        invoice["created_at"],
        invoice["supplier"] or "",
        invoice["inn"] or "",
        invoice["doc_no"] or "",
        invoice["doc_date"] or "",
        f"{invoice['amount']:.2f}" if invoice["amount"] is not None else "",
        f"{invoice['vat_amount']:.2f}" if invoice["vat_amount"] is not None else "",
        invoice["project"] or "",
        invoice["article"] or "",
        STATUS_RU.get(invoice["status"], invoice["status"]),
        invoice["decided_by"] or "",
        invoice["decided_at"] or "",
        invoice["reject_reason"] or "",
    ]


def write_csv(path: str, invoices) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter=";")
        writer.writerow(HEADERS)
        for invoice in invoices:
            writer.writerow(row_for(invoice))
    return path


def push_row(url: str, secret: str, row: list, sheet: str = "Счета", timeout: int = 10) -> bool:
    if not url:
        return False
    payload = json.dumps({"secret": secret, "sheet": sheet, "row": row},
                         ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
        return bool(body.get("ok"))
    except (urllib.error.URLError, ValueError, TimeoutError, OSError) as exc:
        print(f"[sheets] не отправлено: {exc}")
        return False
