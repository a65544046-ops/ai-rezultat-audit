#!/usr/bin/env python3
"""Офлайн-тест карточки счёта: проект, статья, назначение, поставщик.

Проверяет разбор по реальному счёту № 5150 (Елена Афанасьева) и подписям
«Проект 0887 статья ремонт и ТО», «Проект Jcb 0611 статья ТО и ремонт»,
«Проект АУП статья аренда офиса». Без сети, токена и Telegram.

Запуск: python3 invfix_test.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from types import SimpleNamespace

import docread
from bot import Bot

BOT_DIR = os.path.dirname(os.path.abspath(__file__))
INVOICE_PDF = os.path.join(
    BOT_DIR, "входящие", "2026-11-24",
    "163348_AfanasevaElena4_Счет на оплату _ 5150 от 23.11.2026.pdf",
)

INVOICE_TEXT_FALLBACK = """Внимание! Счет действителен в течении трех рабочих дней. Оплата данного счета
означает согласие с условиями поставки товара. Товар отпускается по
факту прихода денег на р/с Поставщика, самовывозом или отгрузкой через
транспортную компанию, при наличии доверенности и паспорта.
Банк получателя
ИНН 5047079990 КПП 504701001 Сч. № 40702810815100000104
ООО ТК "ПромМаш" Вид оп. 01 Срок плат.
Счет на оплату № 5150 от 23 ноября 2026 г.
Поставщик: ООО ТК "ПромМаш", ИНН 5047079990, КПП 504701001, Московская область,
Покупатель: ООО "РЕЗУЛЬТАТ", ИНН 9734027066
№ Артикул Товары (работы, услуги) Количество Сумма
1 000017257 ДИСК ЩЕТОЧНЫЙ 120х550мм беспроставочный ( Первичка ) БИЛАЙН 88 шт 230,00 20 240,00
Итого: 20 240,00
В т.ч. НДС (22%): 3 649,84
Итого с НДС: 20 240,00
БЕЗ УЧЕТА СТОИМОСТИ ДОСТАВКИ"""

JUNK_PARTS = ("факту прихода", "самовывоз", "отгрузкой через", "денег на р/с",
              "в том числе ндс", "в т.ч. ндс", "оплата по договору")

FAILS: list[str] = []


def check(name: str, condition, detail: str = "") -> None:
    if condition:
        print(f"PASS  {name}")
    else:
        print(f"FAIL  {name} {detail}")
        FAILS.append(name)


def eq(name: str, actual, expected) -> None:
    check(name, actual == expected, f"→ {actual!r}, ожидалось {expected!r}")


def has(name: str, haystack: str, needle: str) -> None:
    check(name, needle.lower() in (haystack or "").lower(),
          f"нет {needle!r} в {haystack!r}")


class FakeStore:
    def __init__(self, invoices):
        self._rows = {row["id"]: dict(row) for row in invoices}

    def invoice(self, invoice_id):
        return self._rows.get(invoice_id)

    def latest_pending_invoice(self, chat_id, thread_id):
        rows = [row for row in self._rows.values()
                if row["status"] == "pending" and row["chat_id"] == chat_id
                and row["thread_id"] == thread_id]
        return rows[-1] if rows else None

    def update_invoice(self, invoice_id, **fields):
        self._rows[invoice_id].update(fields)

    def refs(self, kind, limit=30):
        values = {
            "project": docread.PROJECT_NAMES + ["Офис"],
            "article": ["ЕНП", "НДС", "НДФЛ", "Взносы", "Зарплата", "Ремонт",
                        "Прочее"] + docread.ARTICLE_PREFERRED,
        }[kind]
        return values[:limit]

    def add_ref(self, kind, value):
        pass

    def all_invoices(self):
        return list(self._rows.values())


class FakeTG:
    def __init__(self):
        self.sent: list[tuple[str, dict]] = []
        self.edited: list[tuple[str, dict]] = []

    def send_message(self, chat_id, text, thread_id=None, **kwargs):
        self.sent.append((text, kwargs))
        return {"message_id": 99}

    def edit_message_text(self, chat_id, message_id, text, reply_markup=None):
        self.edited.append((text, reply_markup))
        return {"message_id": message_id}


def make_invoice(**overrides) -> dict:
    row = {
        "id": 6, "chat_id": "<GROUP_CHAT_ID>", "thread_id": 5, "message_id": 1,
        "supplier": None, "inn": None, "kpp": None, "doc_no": None, "doc_date": None,
        "amount": 0.0, "vat_rate": None, "vat_amount": None, "subject": None,
        "project": "", "article": "", "status": "pending", "payer_ok": 1,
        "flags": "", "created_by": "Елена", "creator_id": 1, "created_at": "2026-11-24T16:33:50+03:00",
        "decided_by": None, "decided_at": None, "reject_reason": None,
        "bank_account": None, "bank_name": None, "bik": None, "corr_account": None,
    }
    row.update(overrides)
    return row


def make_bot(store: FakeStore) -> Bot:
    bot = Bot.__new__(Bot)
    bot.store = store
    bot.config = SimpleNamespace(ledger_dir=tempfile.mkdtemp(prefix="invfix-"),
                                 sheets_url="", sheets_token="")
    bot.tg = FakeTG()
    return bot


def invoice_text() -> str:
    if os.path.exists(INVOICE_PDF):
        text = docread.extract_text(INVOICE_PDF)
        if len(text.strip()) > 30:
            return text
    return INVOICE_TEXT_FALLBACK


def test_project_article() -> None:
    print("\n1. Проект и статья из подписи к файлу")
    cases = [
        ("Проект 0887 статья ремонт и ТО", "Люгонг 0887", "ТО и ремонт"),
        ("Проект Jcb 0611 статья ТО и ремонт", "JCB 0611", "ТО и ремонт"),
        ("Проект АУП статья аренда офиса", "АУП", "Аренда офиса"),
    ]
    for caption, project, article in cases:
        context = docread.parse_context("", caption)
        eq(f"«{caption}» → проект", context["project"], project)
        eq(f"«{caption}» → статья", context["article"], article)


def test_real_invoice() -> None:
    print("\n2. Реальный счёт № 5150 (ООО ТК «ПромМаш»)")
    text = invoice_text()
    data = docread.parse_invoice(text, "Проект 0887 статья ремонт и ТО")
    has("поставщик распознан по названию", data.get("supplier") or "", "ПромМаш")
    check("поставщик не «уточнить»", (data.get("supplier") or "") != "уточнить",
          f"→ {data.get('supplier')!r}")
    eq("ИНН поставщика", data.get("inn"), "5047079990")
    eq("номер счёта", data.get("doc_no"), "5150")
    eq("дата счёта", data.get("doc_date"), "23.11.2026")
    eq("сумма", data.get("amount"), 20240.0)
    eq("НДС 22%", data.get("vat_amount"), 3649.84)
    eq("проект из подписи", data.get("project"), "Люгонг 0887")
    eq("статья из подписи", data.get("article"), "ТО и ремонт")
    eq("назначение", data.get("purpose"), "Щёточные диски (ТО и ремонт)")
    purpose = (data.get("purpose") or "").lower()
    check("назначение без договорного мусора",
          not any(part in purpose for part in JUNK_PARTS), f"→ {purpose!r}")
    check("назначение без «уточнить»", "уточнить" not in purpose, f"→ {purpose!r}")


def test_purpose_sources() -> None:
    print("\n3. Назначение из подписи и защита от мусора")
    text = invoice_text()
    eq("«ТО и ремонт Щёточные диски»",
       docread.purpose_from_caption("ТО и ремонт Щёточные диски", "ТО и ремонт"),
       "Щёточные диски (ТО и ремонт)")
    boilerplate = ("Товар отпускается по факту прихода денег на р/с Поставщика, "
                   "самовывозом или отгрузкой через транспортную компанию.")
    eq("договорная формулировка отброшена", docread.purpose_from_items(boilerplate), None)
    eq("«оплата по договору» без предмета отброшена",
       docread.purpose_from_payment("Назначение платежа: Оплата по договору № 12 от 01.01.2026"),
       None)
    check("предмет из позиции счёта",
          "щёточн" in (docread.purpose_from_items(text) or "").lower(),
          f"→ {docread.purpose_from_items(text)!r}")
    check("в счёте нет мусорного назначения",
          not any(part in (docread.purpose_from_payment(text) or "").lower()
                  for part in JUNK_PARTS))


def test_supplier_fallback() -> None:
    print("\n4. Поставщик: ИНН вместо «уточнить»")
    only_inn = ("Счёт на оплату № 77 от 02.02.2026\n"
                "ИНН 5047079990\nИтого: 500,00")
    data = docread.parse_invoice(only_inn)
    eq("поставщик = ИНН", data.get("supplier"), "ИНН 5047079990")
    no_name = docread.parse_invoice("Счёт № 1\nИтого: 100,00")
    check("нет названия и ИНН — не выдумываем",
          (no_name.get("supplier") or "") in ("", None, "уточнить"),
          f"→ {no_name.get('supplier')!r}")
    buyer_only = docread.parse_invoice(
        'Покупатель: ООО "РЕЗУЛЬТАТ", ИНН 9734027066\nСчёт № 2\nИтого: 100,00')
    check("покупатель не становится поставщиком",
          "РЕЗУЛЬТАТ" not in (buyer_only.get("supplier") or "").upper(),
          f"→ {buyer_only.get('supplier')!r}")


class EmptyRefStore(FakeStore):
    def refs(self, kind, limit=30):
        return []


def test_card() -> None:
    print("\n5. Карточка счёта и кнопки")
    data = docread.parse_invoice(invoice_text(), "Проект 0887 статья ремонт и ТО")
    unresolved = make_invoice(
        supplier=data["supplier"], inn=data["inn"], doc_no=data["doc_no"],
        doc_date=data["doc_date"], amount=data["amount"], vat_rate=data["vat_rate"],
        vat_amount=data["vat_amount"], subject=data["purpose"],
        project="", article="", flags="",
    )
    store = FakeStore([unresolved])
    bot = make_bot(store)
    card = bot._invoice_card(unresolved)
    has("в карточке «Назначение»", card, "Назначение:")
    check("в карточке нет «Предмет»", "Предмет" not in card, f"→ {card!r}")
    has("назначение в карточке", card, "Щёточные диски (ТО и ремонт)")
    has("сумма в карточке", card, "20 240,00")
    has("НДС в карточке", card, "НДС 22%")
    has("поставщик в карточке", card, "ПромМаш")
    check("проект предлагается выбрать", "— выберите" in card, f"→ {card!r}")
    has("в карточке «Проект»", card, "Проект:")
    has("в карточке «Статья»", card, "Статья:")
    check("в карточке нет «уточнить»", "уточнить" not in card.lower(), f"→ {card!r}")

    keyboard = bot._invoice_keyboard(unresolved["id"])["inline_keyboard"]
    callbacks = [button["callback_data"] for row in keyboard for button in row]
    check("кнопки проекта есть", any(item.startswith("ipv:") for item in callbacks),
          f"→ {callbacks}")
    project_buttons = [button["text"] for row in keyboard for button in row
                       if button["callback_data"].startswith("ipv:")]
    eq("первая кнопка проекта", project_buttons[0] if project_buttons else None, "Люгонг 0887")
    check("все машины в кнопках",
          {"Люгонг 0887", "JCB 0611", "JCB 0610", "Люгонг 3758", "Люгонг РСК 8236", "АУП"}
          <= set(project_buttons), f"→ {project_buttons}")
    check("кнопки статьи есть", any(item.startswith("isv:") for item in callbacks),
          f"→ {callbacks}")
    empty_bot = make_bot(EmptyRefStore([unresolved]))
    empty_rows = [button["text"] for row in empty_bot._invoice_keyboard(6)["inline_keyboard"]
                  for button in row]
    check("кнопки машин есть даже при пустом справочнике",
          {"Люгонг 0887", "JCB 0611", "JCB 0610", "Люгонг 3758", "Люгонг РСК 8236", "АУП"}
          <= set(empty_rows), f"→ {empty_rows}")
    check("есть согласование", "ia:6" in callbacks, f"→ {callbacks}")

    legacy = dict(unresolved, subject="факту прихода денег на р/с Поставщика, самовывозом")
    store = FakeStore([legacy])
    bot = make_bot(store)
    legacy_card = bot._invoice_card(legacy)
    check("старый мусорный «Предмет» не показывается",
          "факту прихода" not in legacy_card.lower(), f"→ {legacy_card!r}")
    has("вместо мусора — «не распознано»", legacy_card, "— не распознано")

    resolved = dict(unresolved, project=data["project"], article=data["article"])
    store = FakeStore([resolved])
    bot = make_bot(store)
    card = bot._invoice_card(resolved)
    has("проект в карточке", card, "Люгонг 0887")
    has("статья в карточке", card, "ТО и ремонт")
    check("распознанный счёт без подсказки", "— выберите" not in card, f"→ {card!r}")
    callbacks = [button["callback_data"] for row in bot._invoice_keyboard(resolved["id"])["inline_keyboard"]
                 for button in row]
    check("для распознанного нет кнопок выбора",
          not any(item.startswith(("ipv:", "isv:")) for item in callbacks), f"→ {callbacks}")


def test_other_layouts() -> None:
    print("\n7. Другие раскладки счёта (ПРОФИЛЬ: ярлык без двоеточия, банк выше)")
    text = """ПАО Сбербанк г. Москва
БИК
Сч. Nº
044525225
Банк получателя
ИНН 9715390362
ООО "ПРОФИЛЬ"
Получатель
Счет на оплату Nº 217 от 18 ноября 2026 г.
Поставщик
ООО "ПРОФИЛЬ", ИНН 9715390362, КПП 771501001
Покупатель
ООО "РЕЗУЛЬТАТ", ИНН 9734027066
Основание:
Nº 11/09/2026 от 18.09.2026
N°
Товары (работы, услуги)
Кол-во
Выезд к заказчику
Работа в объеме регламента "ТО-2000 моточасов"
Итого:
102 030,00
В том числе НДС 22%:
18 398,86
Товар отпускается по факту прихода денег на р/с Поставщика, самовывозом."""
    data = docread.parse_invoice(text)
    has("поставщик при ярлыке без двоеточия", data.get("supplier") or "", "ПРОФИЛЬ")
    check("банк не становится поставщиком",
          "банк" not in (data.get("supplier") or "").lower(), f"→ {data.get('supplier')!r}")
    eq("ИНН поставщика", data.get("inn"), "9715390362")
    eq("назначение — первая позиция, не колонтитул", data.get("purpose"), "Выезд к заказчику")
    check("номер-дата из «Основание» не стало назначением",
          "11/09/2026" not in (data.get("purpose") or ""), f"→ {data.get('purpose')!r}")

    own_inn = docread.parse_invoice("Счёт № 3\nИНН 9734027066\nИтого: 100,00")
    check("ИНН плательщика не становится ИНН поставщика", own_inn.get("inn") is None,
          f"→ {own_inn.get('inn')!r}")


def test_followup_messages() -> None:
    print("\n6. Проект/статья отдельным сообщением в теме счетов")
    invoice = make_invoice(subject="Щёточные диски", project="", article="")
    store = FakeStore([invoice])
    bot = make_bot(store)
    message = {"chat": {"id": "<GROUP_CHAT_ID>", "type": "supergroup"}, "message_id": 500,
               "from": {"id": 1, "first_name": "Елена"}}

    check("«Статья ремонт и то» принята",
          bot._invoice_context_text(message, "Статья ремонт и то", 5) is True)
    eq("статья записана из сообщения", store.invoice(6)["article"], "ТО и ремонт")

    check("«Проект 0887 елена написала же» принят",
          bot._invoice_context_text(message, "Проект 0887 елена написала же", 5) is True)
    eq("проект записан из сообщения", store.invoice(6)["project"], "Люгонг 0887")

    check("болтовня без проекта/статьи не трогает счёт",
          bot._invoice_context_text(message, "Елена почему 2 проекта то ?", 5) is False)
    check("текст вне темы не трогает счёт",
          bot._invoice_context_text({"chat": {"id": -1, "type": "supergroup"},
                                     "message_id": 501}, "Статья лизинг", 9) is False)


def main() -> int:
    test_project_article()
    test_real_invoice()
    test_purpose_sources()
    test_supplier_fallback()
    test_card()
    test_other_layouts()
    test_followup_messages()
    print()
    if FAILS:
        print(f"ПРОВАЛ: {len(FAILS)} из {len(FAILS)} проверок: " + "; ".join(FAILS))
        return 1
    print("ИТОГ: все проверки пройдены")
    return 0


if __name__ == "__main__":
    sys.exit(main())
