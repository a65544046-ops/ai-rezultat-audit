#!/usr/bin/env python3
"""Локальный стенд: разбор файлов без Telegram.

Примеры:
    python3 -B local_test.py "тест/Счёт_тест.docx"
    python3 -B local_test.py входящие/2026-11-17/*.jpg
    python3 -B local_test.py ~/Documents/ДС*.pdf

Показывает извлечённый текст, поля, карточку счёта или отчёт по договору.
Ничего не отправляет в Telegram и не пишет в рабочую базу.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile

from bot import Bot
from docread import (extract_text, looks_like_contract, looks_like_invoice,
                     parse_contract, parse_invoice)
from store import Store


def show(path: str, bot: Bot) -> None:
    print("=" * 70)
    print(path)
    if not os.path.exists(path):
        print("  файл не найден")
        return
    text = extract_text(path)
    print(f"  символов после извлечения: {len(text)}")
    if not text.strip():
        print("  текст не распознан")
        return
    print("  начало текста: " + " | ".join(text.strip().splitlines()[:6]))

    if looks_like_invoice(text):
        data = parse_invoice(text)
        score = sum(1 for value in (data.get("inn"), data.get("doc_no"), data.get("amount")) if value)
        print("\n  РАСПОЗНАНО КАК СЧЁТ")
        print(f"  поставщик: {data['supplier']} | ИНН: {data['inn']} | КПП: {data['kpp']}")
        print(f"  номер: {data['doc_no']} | дата: {data['doc_date']}")
        print(f"  сумма: {data['amount']} | НДС: {data['vat_rate']}% = {data['vat_amount']}")
        print(f"  назначение: {data['purpose']} | проект: {data['project']} | статья: {data['article']}")
        print(f"  плательщик ООО «Результат»: {data['payer_ok']} | флаги: {data['flags']}")
        print(f"  уверенность (0-3): {score}")
        if score <= 1 and len(text) < 600:
            print("\n  БОТ ОТКАЖЕТСЯ: «не смог надёжно разобрать»")
            return
        invoice_id = bot.store.create_invoice(-1, None, 1, data, "@local", 0)
        card = bot._invoice_card(bot.store.invoice(invoice_id))
        print("\n  КАРТОЧКА:")
        print("  " + card.replace("\n", "\n  "))
    elif looks_like_contract(text):
        parsed = parse_contract(text)
        print("\n  РАСПОЗНАНО КАК ДОГОВОР")
        print(f"  тип: {parsed['doc_type']} | вердикт: {parsed['verdict']}")
        print(f"  стороны: {parsed['parties']}")
        print(f"  цена: {parsed['price']}")
        print(f"  не найдено: {parsed['missing']}")
    else:
        print("\n  НЕ СЧЁТ И НЕ ДОГОВОР — бот просто сохранит файл")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="+")
    args = parser.parse_args()
    bot = Bot(token_override="0:local")
    bot.store = Store(os.path.join(tempfile.mkdtemp(), "local.db"))
    for path in args.files:
        show(os.path.expanduser(path), bot)


if __name__ == "__main__":
    main()
