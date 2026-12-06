"""Чтение документов и разбор реквизитов: PDF, DOCX, XLSX, сканы (OCR), текст."""
from __future__ import annotations

import html
import os
import re
import subprocess
import sys
import zipfile

BOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(BOT_DIR, "libs"))

OCR_BIN = os.path.join(BOT_DIR, "bin", "ocr")

MONEY_RE = re.compile(r"(\d{1,3}(?:[ \u00a0]\d{3})*(?:[.,]\d{2})|\d+[.,]\d{2})")
INN_RE = re.compile(r"ИНН\s*(?:/\s*КПП)?\s*[:\s№]*([0-9]{10,12})")
KPP_RE = re.compile(r"КПП\s*[:\s№/]*(\d{9})(?!\d)")
ORG_RE = re.compile(r"(ООО|АО|ПАО|ЗАО|ИП)\s*[«\"“]([^»\"”]{2,80})[»\"”]")
DOC_NO_RE = re.compile(r"(?:Сч[её]т|Счёт)\s*(?:на\s+оплату)?\s*(?:№|Nº|N°|N|No|[лЛ][º°])\.?\s*([0-9A-Za-zА-Яа-яЁё/_\-]+)", re.I)
DOC_DATE_RE = re.compile(r"(?:Дата|от|ог|or)\s*:?\s*(\d{1,2}[.\-/]\d{1,2}[.\-/]\d{2,4})", re.I)

COMPANY_INN = "9734027066"

BANK_ACC_RE = re.compile(r"Р/сч\.?\s*:?\s*(\d{20})", re.I)
BIK_RE = re.compile(r"БИК\s*:?\s*(\d{9})", re.I)
CORR_RE = re.compile(r"К/с\s*:?\s*(\d{20})", re.I)
PLATE_RE = re.compile(r"\b[АВЕКМНОРСТУХ]\s?\d{3}\s?[АВЕКМНОРСТУХ]{2}\s?\d{2,3}\b", re.I)


def clean(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\u2009", " ")
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def money(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


def parse_money(raw: str | None) -> float | None:
    if not raw:
        return None
    cleaned = raw.replace(" ", "").replace("\u00a0", "").replace(",", ".")
    try:
        return round(float(cleaned), 2)
    except ValueError:
        return None


# ---------- извлечение текста ----------

def _pdf_text(path: str) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(path)
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:
        return ""


def _docx_text(path: str) -> str:
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8", "replace")
    xml = xml.replace("</w:p>", "\n").replace("<w:tab/>", "    ").replace("<w:br/>", "\n")
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def _xlsx_text(path: str) -> str:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        parts = []
        if "xl/sharedStrings.xml" in names:
            shared = archive.read("xl/sharedStrings.xml").decode("utf-8", "replace")
            parts.extend(html.unescape(text) for text in re.findall(r"<t[^>]*>(.*?)</t>", shared, re.S))
    return "\n".join(parts)


def ocr_text(path: str, timeout: int = 180) -> str:
    if not os.path.exists(OCR_BIN):
        return ""
    try:
        result = subprocess.run([OCR_BIN, path], capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.decode("utf-8", "replace")


def extract_text(path: str) -> str:
    """Возвращает текст документа; для сканов — через OCR."""
    low = path.lower()
    text = ""
    if low.endswith(".pdf"):
        text = _pdf_text(path)
        if len(text.strip()) < 40:
            text = ocr_text(path) or text
    elif low.endswith(".docx"):
        try:
            text = _docx_text(path)
        except (zipfile.BadZipFile, KeyError, OSError):
            text = ""
    elif low.endswith(".xlsx"):
        try:
            text = _xlsx_text(path)
        except (zipfile.BadZipFile, KeyError, OSError):
            text = ""
    elif low.endswith((".jpg", ".jpeg", ".png", ".heic", ".tiff")):
        text = ocr_text(path)
    else:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            text = ""
    return clean(text)


# ---------- счёт ----------

def looks_like_invoice(text: str) -> bool:
    low = text.lower()
    markers = ["счет", "счёт", "инн", "к оплате", "ндс", "итого", "плательщик"]
    return sum(1 for marker in markers if marker in low) >= 3


def looks_like_contract(text: str) -> bool:
    low = text.lower()
    markers = ["договор", "стороны", "предмет договора", "исполнитель", "заказчик"]
    return sum(1 for marker in markers if marker in low) >= 2


# ---------- проект, статья, назначение ----------

PROJECT_MACHINES = [
    "Люгонг 0887", "JCB 0611", "JCB 0610", "Люгонг 3758", "Люгонг РСК 8236",
]
PROJECT_AUP = "АУП"
PROJECT_NAMES = PROJECT_MACHINES + [PROJECT_AUP]
PROJECT_BY_CODE = {
    "0887": "Люгонг 0887",
    "0611": "JCB 0611",
    "0610": "JCB 0610",
    "3758": "Люгонг 3758",
    "8236": "Люгонг РСК 8236",
}

# Порядок кнопок выбора статьи в карточке счёта.
ARTICLE_PREFERRED = ["ТО и ремонт", "ГСМ", "Лизинг", "Аренда", "Запчасти",
                     "Доставка", "Аренда офиса"]

ARTICLE_ALIASES = [
    (r"аренд\w*\s+офис|\bофис", "Аренда офиса"),
    (r"\bаренд", "Аренда"),
    (r"то\s+и\s+ремонт|ремонт|\bто\b", "ТО и ремонт"),
    (r"гсм|топлив", "ГСМ"),
    (r"лизинг", "Лизинг"),
    (r"запчаст", "Запчасти"),
    (r"доставк", "Доставка"),
    (r"\bенп\b|единый\s+налог", "ЕНП"),
    (r"\bндс\b", "НДС"),
    (r"\bндфл\b", "НДФЛ"),
    (r"взнос", "Взносы"),
    (r"зарплат|\bфот\b", "Зарплата"),
]

ARTICLE_MARKERS = {
    "ТО и ремонт": ("ремонт", "то и ремонт"),
    "ГСМ": ("гсм", "топлив"),
    "Лизинг": ("лизинг",),
    "Аренда": ("аренд",),
    "Запчасти": ("запчаст",),
    "Доставка": ("доставк",),
    "Аренда офиса": ("офис", "аренд"),
    "ЕНП": ("енп", "единый налог"),
    "НДС": ("ндс",),
    "НДФЛ": ("ндфл",),
    "Взносы": ("взнос",),
    "Зарплата": ("зарплат", "фот"),
}

JUNK_MARKERS = (
    "факту прихода", "самовывоз", "отгрузкой через", "в том числе ндс", "в т.ч. ндс",
    "без учета стоимости доставки", "без учёта стоимости доставки", "оплата данного счета",
    "счет действителен", "счёт действителен", "товар отпускается", "образец заполнения",
    "банк получателя", "уведомление об оплате", "при наличии доверенности",
    "транспортную компанию", "рез. поле", "наз. пл.", "сч. №", "бик", "корр. счет",
    "корр. счёт", "р/сч", "к/сч",
)

ITEM_HEADER_RE = re.compile(
    r"товары\s*\(работы|наименование\s+(?:товар|работ|услуг)|№\s*артикул|артикул\s+наименование",
    re.I,
)
ROW_NO_RE = re.compile(r"^\s*\d{1,3}[.)]?\s+")
SKU_RE = re.compile(r"^([0-9A-Za-zА-Яа-яЁё/_\-]{4,})\s+")
QTY_RE = re.compile(
    r"\s+\d{1,6}(?:[.,]\d+)?\s*(?:шт|компл|ед|уп|пар|рул|пач|кг|л|м|мм|усл)\.?\b", re.I)
PRICE_RE = re.compile(r"\s+\d[\d ]*[.,]\d{2}\s*$")

PRODUCT_RULES = (
    (r"диск\w*\s+щеточн|щеточн\w*\s+диск|\bщетк(?:а|и|у|ой|ам|ами|ах)\b", "Щёточные диски"),
)

PURPOSE_STOPWORDS = {
    "проект", "проекта", "проекту", "статья", "статьи", "статью", "статей",
    "это", "этот", "эта", "же", "надо", "нужно", "укажите", "один", "одну",
    "второй", "вторая", "запасной", "другую", "оденем", "пожл", "пожалуйста",
    "по", "и", "на", "за", "в", "для", "с", "к", "от", "до", "или", "не", "то",
    "ауп", "люгонг", "jcb", "рск", "ремонт", "аренда", "офис", "офиса", "гсм",
    "лизинг", "топливо", "запчасти", "доставка", "руб", "рублей", "счет", "счёт",
}

RU_MONTHS = {
    "января": "01", "февраля": "02", "марта": "03", "апреля": "04", "мая": "05",
    "июня": "06", "июля": "07", "августа": "08", "сентября": "09", "октября": "10",
    "ноября": "11", "декабря": "12",
}


def _lower(text: str) -> str:
    return (text or "").lower().replace("ё", "е")


def _project_by_segment(segment: str) -> str | None:
    code = re.search(r"(?<!\d)(0887|0611|0610|3758|8236)(?!\d)", segment)
    if code:
        return PROJECT_BY_CODE[code.group(1)]
    if re.search(r"\bауп\b|\bофис|управлен|административ", segment):
        return PROJECT_AUP
    return None


def parse_project(text: str, allow_bare: bool = True) -> str | None:
    """Проект из текста: «проект 0887», «проект Jcb 0611», «проект АУП», «офис»."""
    low = _lower(text)
    if not low:
        return None
    for match in re.finditer(r"проект\w*\s*[:\-–—№]?\s*([^\n]{0,60})", low):
        found = _project_by_segment(match.group(1))
        if found:
            return found
    if allow_bare:
        for code, name in PROJECT_BY_CODE.items():
            if re.search(rf"(?<!\d){code}(?!\d)", low):
                return name
        if re.search(r"\bауп\b", low):
            return PROJECT_AUP
    return None


def canon_article(raw: str) -> str | None:
    value = re.sub(r"\s+", " ", (raw or "").strip(" .,;:·—-–—"))
    if not value:
        return None
    low = _lower(value)
    for pattern, name in ARTICLE_ALIASES:
        if re.search(pattern, low):
            return name
    value = value[:80]
    return value[0].upper() + value[1:]


def parse_article_field(text: str) -> str | None:
    """Статья после слова «статья»: «статья ремонт и ТО» → «ТО и ремонт»."""
    match = re.search(r"стать[яию]\s*[:\-–—№]?\s*([^\n,;]{1,100})", text, re.I)
    if not match:
        return None
    return canon_article(match.group(1))


def guess_article(text: str) -> str | None:
    """Статья по словарю в произвольном тексте (подпись к файлу)."""
    low = _lower(text)
    if not low:
        return None
    for pattern, name in ARTICLE_ALIASES:
        if re.search(pattern, low):
            return name
    return None


DOC_NUMBER_ONLY_RE = re.compile(
    r"(?:n\s*[º°o]?\.?|№)\s*\d[\d/.\- ]*(?:от\s*\d[\d/.\- ]*)?", re.I)
DATE_ONLY_RE = re.compile(r"\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4}", re.I)


def is_junk_line(line: str) -> bool:
    low = _lower(line).strip()
    if not low:
        return True
    if any(marker in low for marker in JUNK_MARKERS):
        return True
    if DOC_NUMBER_ONLY_RE.fullmatch(low.strip(" .,;:")) or DATE_ONLY_RE.fullmatch(low.strip(" .,;:")):
        return True
    if "оплата по договору" in low:
        tail = low.split("оплата по договору", 1)[1]
        tail = re.sub(r"[№#]?\s*[\d./\-]+|от\s+\d.*", " ", tail)
        if not re.findall(r"[а-яе]{4,}", tail):
            return True
    return False


ITEM_COLUMN_WORDS = {"кол-во", "количество", "цена", "сумма", "ед.", "ед", "шт.",
                    "шт", "ставка", "артикул", "товары", "услуги", "наименование"}


def _clean_item_line(line: str) -> str | None:
    value = (line or "").strip()
    if not value or is_junk_line(value):
        return None
    if _lower(value).strip(" .") in ITEM_COLUMN_WORDS:
        return None
    value = ROW_NO_RE.sub("", value, count=1)
    sku = SKU_RE.match(value)
    if sku and any(ch.isdigit() for ch in sku.group(1)):
        value = value[sku.end():]
    value = QTY_RE.split(value, maxsplit=1)[0]
    value = PRICE_RE.sub("", value)
    value = re.split(r"\s+\d[\d ]*[.,]\d{2}\b", value, maxsplit=1)[0]
    value = re.sub(r"\(\s+", "(", value)
    value = re.sub(r"\s+\)", ")", value)
    value = re.sub(r"\s+", " ", value).strip(" .,;:—-")
    if len(value) < 3 or not re.search(r"[A-Za-zА-Яа-яЁё]{2}", value):
        return None
    return value


def _normalize_item(value: str) -> str:
    low = _lower(value)
    for pattern, name in PRODUCT_RULES:
        if re.search(pattern, low):
            return name
    if value.isupper():
        value = value[0] + value[1:].lower()
    return value[:90].rstrip() + ("…" if len(value) > 90 else "")


def purpose_from_items(text: str) -> str | None:
    """Назначение — первая позиция товаров/услуг счёта или УПД."""
    lines = (text or "").splitlines()
    start = None
    for index, line in enumerate(lines):
        if ITEM_HEADER_RE.search(line):
            start = index + 1
            break
    if start is not None:
        for line in lines[start:]:
            low = _lower(line).strip()
            if re.match(r"(?:итого|всего|в\s+т\.ч|ндс|сумма|двадцать|прописью)", low):
                break
            item = _clean_item_line(line)
            if item:
                return _normalize_item(item)
    for line in lines:
        if not re.match(r"^\s*\d{1,3}[.)]?\s+\S{4,}", line):
            continue
        if not re.search(r"\d[\d ]*[.,]\d{2}", line):
            continue
        item = _clean_item_line(line)
        if item:
            return _normalize_item(item)
    return None


def purpose_from_payment(text: str) -> str | None:
    match = re.search(r"(?:Назначение платежа|Основание)\s*[:\-]?\s*([^\n]{3,160})", text, re.I)
    if not match:
        return None
    value = re.sub(r"\s+", " ", match.group(1)).strip(" .,;:—-")
    if len(value) < 3 or is_junk_line(value):
        return None
    return value[:120]


def purpose_from_caption(caption: str, article: str | None) -> str | None:
    """Назначение из подписи: «ТО и ремонт Щёточные диски» → «Щёточные диски (ТО и ремонт)»."""
    if not caption:
        return None
    words = re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", caption)
    rest = []
    for word in words:
        low = _lower(word)
        if low.isdigit() or low in PROJECT_BY_CODE or low in PURPOSE_STOPWORDS:
            continue
        if len(low) < 3:
            continue
        rest.append(word)
    if not rest:
        return None
    value = _normalize_item(" ".join(rest))
    if len(value) > 90:
        return None
    if article and _lower(article) not in _lower(value):
        return f"{value} ({article})"
    return value


def _with_article(purpose: str | None, article: str | None) -> str | None:
    if not purpose:
        return article
    if not article:
        return purpose
    markers = ARTICLE_MARKERS.get(article, (_lower(article),))
    low = _lower(purpose)
    if any(marker in low for marker in markers):
        return purpose
    return f"{purpose} ({article})"


def parse_context(text: str, caption: str = "") -> dict:
    """Проект, статья и назначение счёта из текста документа и подписи к нему."""
    text = text or ""
    caption = caption or ""
    project = parse_project(caption, allow_bare=True) or parse_project(text, allow_bare=False)
    article = (parse_article_field(caption) or guess_article(caption)
               or parse_article_field(text))
    purpose = purpose_from_items(text)
    if purpose:
        purpose = _with_article(purpose, article)
    else:
        purpose = purpose_from_caption(caption, article) or purpose_from_payment(text)
        purpose = _with_article(purpose, article)
    if not article and purpose:
        article = guess_article(purpose)  # «Предоплата за ГСМ» → статья ГСМ
    return {"project": project, "article": article, "purpose": purpose}


# ---------- счёт ----------

ORG_PLAIN_RE = re.compile(
    r"(ООО|АО|ПАО|ЗАО|ИП)\s+([^\n,]{2,80}?)(?=,\s*(?:ИНН|КПП)|\s+ИНН|[,\n]|$)", re.I)
ORG_QUOTED_RE = re.compile(r"(ООО|АО|ПАО|ЗАО|ИП)\s*[«\"“]([^»\"”\n]{2,80})[»\"”]")


def _supplier_block(text: str) -> str:
    match = re.search(
        r"(?im)^\s*(?:Поставщик|Продавец|Исполнитель)\s*(?:\([^)\n]{0,40}\))?\s*[:\-]?\s*(.{0,400})",
        text, re.S)
    if not match:
        match = re.search(
            r"(?:Поставщик|Продавец|Исполнитель)\s*[:\-]\s*(.{0,400})", text, re.I | re.S)
    block = match.group(1) if match else text[:600]
    return re.split(r"\n?\s*(?:Покупател|Плательщик)\w*", block, maxsplit=1, flags=re.I)[0]


def _strip_payer_lines(text: str) -> str:
    return "\n".join(line for line in text.splitlines()
                     if not re.match(r"\s*(?:Покупател|Плательщик)\w*", line, re.I))


def _format_org(prefix: str, name: str) -> str:
    name = re.sub(r"\s+", " ", (name or "")).strip()
    name = re.sub(r"\"([^\"]*)\"", r"「\1」", name).replace("「", "«").replace("」", "»")
    name = name.strip(" .,;:-")
    if not name:
        return ""
    if "«" in name:
        return f"{prefix.upper()} {name}"
    return f"{prefix.upper()} «{name}»"


def _is_bank_org(name: str) -> bool:
    return bool(re.search(r"банк", _lower(name)))


def supplier_name(text: str) -> str | None:
    """Название поставщика; кавычки любые, покупателя и банк не берём."""
    for source in (_supplier_block(text), _strip_payer_lines(text)):
        for regex in (ORG_PLAIN_RE, ORG_QUOTED_RE):
            for match in regex.finditer(source):
                name = _format_org(match.group(1), match.group(2))
                if name and not _is_bank_org(name):
                    return name
    return None


def _ru_date(text: str) -> str | None:
    match = re.search(r"от\s+(\d{1,2})\s+([А-Яа-яЁё]+)\s+(\d{4})", text)
    if not match:
        return None
    month = RU_MONTHS.get(_lower(match.group(2)))
    if not month:
        return None
    return f"{int(match.group(1)):02d}.{month}.{match.group(3)}"


def parse_invoice(text: str, caption: str = "") -> dict:
    data = {"flags": []}
    block = _supplier_block(text)
    data["supplier"] = supplier_name(text)

    inn = INN_RE.search(block) or INN_RE.search(text)
    data["inn"] = inn.group(1) if inn else None
    if data["inn"] == COMPANY_INN:
        data["inn"] = None  # это ИНН плательщика, а не поставщика
    if not data["supplier"] and data["inn"]:
        data["supplier"] = f"ИНН {data['inn']}"
    kpp = KPP_RE.search(block) or KPP_RE.search(text)
    data["kpp"] = kpp.group(1) if kpp else None

    doc_no = DOC_NO_RE.search(text)
    data["doc_no"] = doc_no.group(1).strip(".,") if doc_no else None
    date = re.search(r"Дата\s*:?\s*(\d{1,2}[.\-/]\d{1,2}[.\-/]\d{2,4})", text, re.I)
    if not date:
        date = DOC_DATE_RE.search(text)
    data["doc_date"] = date.group(1) if date else _ru_date(text)

    data["amount"] = _find_amount(text, (
        "Всего к оплате", "Сумма к оплате", "К оплате", "Сумма с НДС", "Итого", "Всего", "Сумма",
    ))
    if data["amount"] is None:
        candidates = []
        for match in re.finditer(r"\d[\d \u00a0]*[.,]\d{2}", text):
            if _is_noise_money(match.group(0), match.start(), text):
                continue
            value = parse_money(match.group(0))
            if value and value >= 1:
                candidates.append(value)
        if candidates:
            data["amount"] = max(candidates)
            data["flags"].append("сумма определена как максимальная — проверьте")
        else:
            data["flags"].append("сумма не найдена")

    vat_rate = None
    rate_match = re.search(r"НДС\s*\(?(\d{1,2})\s*%\)?", text, re.I)
    if rate_match:
        vat_rate = float(rate_match.group(1))

    vat_amount = _find_vat(text, data["amount"])
    if vat_amount is None and vat_rate and data["amount"]:
        vat_amount = round(data["amount"] * vat_rate / (100 + vat_rate), 2)
    data["vat_amount"] = vat_amount

    if vat_rate is None and vat_amount and data["amount"]:
        vat_rate = _infer_rate(data["amount"], vat_amount)
    if vat_rate is None and not vat_amount and re.search(r"без\s+НДС", text, re.I):
        vat_rate = 0.0
    data["vat_rate"] = vat_rate

    if data["amount"] and vat_rate and vat_amount is not None:
        expected = data["amount"] * vat_rate / (100 + vat_rate)
        if abs(expected - vat_amount) > 1.0:
            data["flags"].append(f"НДС не сходится: ожидалось {money(expected)}")

    context = parse_context(text, caption)
    data["purpose"] = context["purpose"]
    data["project"] = context["project"]
    data["article"] = context["article"]
    data["subject"] = context["purpose"]  # legacy-имя колонки в БД: теперь это «Назначение»

    data["bank_account"] = BANK_ACC_RE.search(text).group(1) if BANK_ACC_RE.search(text) else None
    data["bik"] = BIK_RE.search(text).group(1) if BIK_RE.search(text) else None
    data["corr_account"] = CORR_RE.search(text).group(1) if CORR_RE.search(text) else None
    data["bank_name"] = None
    for line in text.splitlines():
        low = line.lower()
        if ("банк" in low or "отделение" in low) and "реквизит" not in low:
            data["bank_name"] = line.strip(" ,")
            break
    plate = PLATE_RE.search(text)
    data["plate"] = plate.group(0) if plate else None

    data["payer_ok"] = COMPANY_INN in text
    if not data["payer_ok"]:
        data["flags"].append("плательщик не ООО «Результат»")
    if not data["doc_no"]:
        data["flags"].append("номер счёта не найден")
    if not data["inn"]:
        data["flags"].append("ИНН поставщика не найден")
    if not data["purpose"]:
        data["flags"].append("назначение не распознано — укажите, за что платим")
    return data


MONEY_TOKEN = r"\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?|\d{1,9}(?:[.,]\d{2})?"



def _is_noise_money(raw: str, start: int, text: str) -> bool:
    """Отсеивает номера документов, пунктов и фрагменты дат — они не суммы."""
    token = (raw or "").strip()
    if not token:
        return True
    before = text[max(0, start - 6):start]
    after = text[start + len(raw):start + len(raw) + 6]
    # фрагмент даты: 12.08.2026 или 2026-11-25
    around = text[max(0, start - 12):start + len(raw) + 8]
    if re.search(r"\d{1,2}[.\-/]\d{1,2}[.\-/]\d{2,4}", around):
        return True
    # дата вида 12.08.2026 — «12.08» это не сумма
    if re.match(r"\.\d{2}\b", after):
        return True
    # номер после «№», «договор», «счет»
    if "№" in before or re.search(r"(сч[её]т|договор|акт|упд)\s*$", before, re.I):
        return True
    digits = re.sub(r"\D", "", token)
    # длинные целые без копеек — это номера документов (001735474), а не суммы
    if "," not in token and "." not in token and len(digits) >= 7:
        return True
    return False


def _find_amount(text: str, labels) -> float | None:
    """Сумма счёта из окна ярлыков («Итого», «Сумма с НДС», «К оплате»).

    Берётся максимум в окне после ярлыка: в таблице счёта последняя колонка —
    итог, он и есть наибольшее число. Номера документов и даты отброшены
    фильтром `_is_noise_money`. Если ярлыков нет — вернётся None, и сработает
    резервный путь с пометкой «проверьте».
    """
    values: list[float] = []
    for label in labels:
        for label_match in re.finditer(label, text, re.I):
            window_start = label_match.end()
            window = text[window_start:window_start + 160]
            for money_match in re.finditer(MONEY_TOKEN, window):
                raw = money_match.group(0)
                absolute = window_start + money_match.start()
                if _is_noise_money(raw, absolute, text):
                    continue
                value = parse_money(raw)
                if value and value >= 1:
                    values.append(value)
    return max(values) if values else None

def _find_vat(text: str, amount: float | None) -> float | None:
    """НДС: собираем числа рядом со словом «НДС» и выбираем подходящее по ставке.

    Порядок в счёте бывает разным («НДС: 18 032,79» или таблица, где значения
    идут после подписей колонок), поэтому берём все кандидаты в окне и
    проверяем, какое из них сходится со стандартной ставкой.
    """
    candidates: list[float] = []
    for match in re.finditer(r"НДС", text, re.I):
        line_start = text.rfind("\n", 0, match.start()) + 1
        before = text[max(line_start, match.start() - 20):match.start()].lower()
        if "без" in before:
            continue
        segment = text[match.end():match.end() + 120]
        for number in re.finditer(MONEY_TOKEN, segment):
            absolute = match.end() + number.start()
            if _is_noise_money(number.group(0), absolute, text):
                continue
            value = parse_money(number.group(0))
            if value and value >= 1:
                candidates.append(value)
    if not candidates:
        return None
    if amount:
        smaller = [value for value in candidates if value < amount - 0.01]
        if not smaller:
            return None
        for rate in (22, 20, 10, 5, 7, 0):
            expected = amount * rate / (100 + rate) if rate else 0
            for value in smaller:
                if abs(value - expected) <= 1.0:
                    return value
        return min(smaller)
    return min(candidates)
def _infer_rate(amount: float, vat: float) -> float | None:
    net = amount - vat
    if net <= 0:
        return None
    rate = vat / net * 100
    for standard in (0, 5, 7, 10, 20, 22):
        if abs(rate - standard) < 0.4:
            return float(standard)
    return round(rate, 2)


# ---------- договор ----------

CONTRACT_CHECKS = [
    ("Стороны и реквизиты", ["инн", "огрн"]),
    ("Предмет", ["предмет"]),
    ("Цена и НДС", ["цена", "стоимост"]),
    ("Сроки", ["срок"]),
    ("Оплата и аванс", ["оплат", "аванс"]),
    ("Ответственность и штрафы", ["ответственн", "штраф", "неустойк"]),
    ("Приёмка", ["приемк", "приёмк"]),
    ("Расторжение", ["расторж"]),
    ("Подсудность", ["подсудн", "арбитраж"]),
    ("Форс-мажор", ["форс-мажор", "непреодолим"]),
    ("Персональные данные", ["персональн"]),
    ("Конфиденциальность", ["конфиденциальн"]),
    ("Антикоррупционная оговорка", ["антикоррупц", "коррупц"]),
]

CORE_CHECKS = {"Предмет", "Цена и НДС", "Ответственность и штрафы", "Подсудность"}

DS_CHECKS = [
    ("Стороны", ["общество", "инн", "огрн"]),
    ("Ссылка на основной договор", ["договор"]),
    ("Суть изменений", ["измен", "дополн"]),
    ("Подписи", ["подпис"]),
    ("Реквизиты", ["банк", "бик", "счет", "счёт"]),
]


def parse_contract(text: str) -> dict:
    low = text.lower()
    is_addendum = "дополнительное соглашение" in low or "доп. соглашение" in low
    checks = DS_CHECKS if is_addendum else CONTRACT_CHECKS
    found, missing = [], []
    for name, keywords in checks:
        (found if any(keyword in low for keyword in keywords) else missing).append(name)

    orgs = [match.group(0) for match in ORG_RE.finditer(text)]
    price = None
    price_match = re.search(r"(?:цена|стоимость)[^\n]{0,80}?([0-9][0-9 \u00a0]*[.,]\d{2})", text, re.I)
    if price_match:
        price = money(parse_money(price_match.group(1)))

    critical = [name for name in missing if name in CORE_CHECKS]
    if is_addendum:
        verdict = "🔴" if len(missing) >= 4 else ("🟡" if missing else "🟢")
    elif len(missing) >= 6 or len(critical) >= 3:
        verdict = "🔴"
    elif missing or critical:
        verdict = "🟡"
    else:
        verdict = "🟢"
    return {
        "doc_type": "Дополнительное соглашение" if is_addendum else "Договор",
        "verdict": verdict,
        "found": found,
        "missing": missing,
        "critical": critical,
        "parties": orgs[:3],
        "price": price,
        "chars": len(text),
    }
