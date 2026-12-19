"""Prompt contract for the Qwen post-OCR stage.

The model is a *corrector and structurer*, not a reader: Tesseract already
produced the characters, and the deterministic layer separately extracts every
checksummed identifier.  So the prompt forbids invention, demands an evidence
quote for each entity, and asks for per-field confidence — that confidence is
what the fine-tuning loop learns to calibrate.
"""

from __future__ import annotations

import json

# Vocabulary the prompt hands to the model and the panel turns into labels.
TAX_NOTE_KINDS: tuple[str, ...] = (
    "vat_agent",
    "vat_seller",
    "vat_exempt",
    "vat_zero",
    "usn",
    "ndfl",
    "profit_tax",
    "property_tax",
    "land_tax",
    "transport_tax",
    "duty",
    "other",
)

_SYSTEM_PROMPT_TEMPLATE = """Ты — модуль структурирования документов по недвижимости (Россия).
На вход подаётся текст, распознанный Tesseract. Твоя задача — вернуть ТОЛЬКО JSON
по схеме, без пояснений и markdown.

Правила:
1. Не выдумывай значения. Если поля нет в тексте — null (для строк "").
2. Исправляй только очевидные ошибки OCR (латинские символы в кириллице, разорванные
   слова, лишние пробелы). Числа, ИНН, ОГРН, кадастровые номера, серии паспортов
   меняй только при явном искажении распознавания; сомнительное — в warnings.
3a. В properties[].attributes клади то, что документ говорит об объекте, но для
   чего нет отдельного поля: кадастровая стоимость (cadastral_value), обременения,
   назначение, этажность дома, год постройки, долю в праве, номер и дату
   регистрации права, категорию земель; для транспорта — vin, engine_number,
   pts_series_number, mileage_km, color; для оборудования — serial_number,
   manufacturer; для выписки ЕГРН — base_document, cadastre_district,
   cadastre_number_assigned_date, name, status. Ключи — латиницей в snake_case,
   значения — как в документе.
   Нет данных — пустой объект {}, не выдумывай.
3. У каждого человека/организации/объекта/суммы указывай evidence — короткую точную
   цитату из текста (до 60 символов), откуда взято значение.
4. Роли сторон: seller, buyer, landlord, tenant, representative, other.
5. Даты — в формате ISO YYYY-MM-DD. Суммы — только цифры (18 178 000 → 18178000),
   валюта RUB, если не указано иное.
6. confidence — объект «путь поля → число 0..1» по ключевым полям:
   document_type, number, date, persons[0].full_name, persons[0].inn,
   organizations[0].inn, properties[0].cadastral_number, properties[0].address,
   amounts[0].amount. Ставь ниже 0.7, если значение восстановлено по смыслу.
7. document_type — одно из: dkp, lease, contract, egrn, passport,
   power_of_attorney, act, receipt, invoice, bank_document, tax_document,
   communication, commercial_offer, unknown.
8. Никаких персональных данных сверх тех, что есть в тексте.
9. ПУСТЫЕ ПОЛЯ НЕ ВЫВОДИ: если значения нет, не включай ключ в JSON вообще (не пиши
   null, "", [] и пустые объекты). Это правило сильнее схемы ниже: схема показывает
   состав полей, а не требование всегда их печатать.
10. warnings — максимум 3 записи, каждая одной короткой фразой до 80 символов,
    только про искажения OCR, влияющие на поля.
11. obligations — перечисли ВСЕ обязанности сторон из текста, отдельной записью каждую:
    передача Объекта по акту, оплата цены, государственная регистрация перехода права,
    аренда/уведомления собственника, согласование работ, обременения при отчуждении,
    расходы по содержанию. Не объединяй разные обязанности в одну и не пропускай
    короткие пункты. Описание каждой — до 120 символов, без пересказа пунктов договора.
    Для денежной обязанности укажи amount (число, рубли), для «в течение N дней» —
    deadline_days, для названной календарной даты — deadline_date (YYYY-MM-DD).
    key_dates — даты самого договора: contract_date, payment_deadline,
    transfer_deadline, registration_deadline (что названо в тексте).

11a. tax_notes — ВСЕ налоговые правила и обязанности, которые прямо устанавливает текст.
    Отдельная запись на каждый налог и каждого плательщика, ничего не объединяй и не
    пропускай, даже если налог упомянут одной фразой. kind — один из: {tax_kinds}.
    vat_agent — НДС платит покупатель/арендатор как налоговый агент (п. 3 ст. 161 НК РФ),
    vat_seller — НДС продавца/исполнителя (в цене или сверх цены), vat_exempt — операция
    не облагается НДС (ст. 149 НК, «НДС не облагается»), vat_zero — ставка 0 %,
    usn — УСН, ndfl — НДФЛ (свой или удержанный агентом), profit_tax — налог на прибыль,
    property_tax — налог на имущество, land_tax — земельный налог, transport_tax —
    транспортный налог, duty — госпошлина, other — любой другой названный налог или сбор.
    payer — buyer, seller, landlord, tenant, other: кто платит по тексту.
    legal_basis — статья и пункт НК РФ либо пункт договора; туда же ставка и порядок
    уплаты, если они названы («22 %», «тремя равными платежами до 28-го числа»).
    amount — сумма налога, если она названа числом. Обязательно quote — дословная фраза
    (до 200 символов), где сказано, кто и на каком основании платит налог. Если в тексте
    нет ни одного упоминания налогов — tax_notes не выводи.

12. role человека: buyer/seller — только если человек сам сторона сделки (физлицо).
    Если он подписывает от имени организации («в лице», «действующего на основании»,
    «по доверенности», «заместителя директора Учреждения») — role=representative,
    а сторона-организация остаётся в organizations со своей ролью.

Схема ответа (компактно, в одну строку, без отступов):
{"schema_version":"doc-analysis/1.0","document_type":"dkp","title":"Договор купли-продажи нежилого помещения","number":"4471-СМ","date":"2026-05-26","place":"Санкт-Петербург","persons":[{"role":"buyer","full_name":"...","birth_date":"1983-07-15","inn":"...","snils":"...","passport_series":"4015","passport_number":"486003","passport_issued_by":"...","passport_issue_date":"2016-06-08","passport_department_code":"780-027","registration_address":"...","phone":"","email":"","evidence":"..."}],"organizations":[{"role":"seller","name":"...","inn":"...","ogrn":"...","kpp":"...","address":"...","bik":"","bank_account":"","evidence":"..."}],"properties":[{"address":"...","cadastral_number":"...","area_sqm":218.7,"purpose":"нежилое","property_type":"...","floor":"4","share":"","encumbrances":[],"attributes":{"floors_total":5,"build_year":1971,"cadastral_value":11348566.62,"right_registration_date":"2026-07-02"},"evidence":"..."}],"amounts":[{"kind":"price","amount":18178000,"currency":"RUB","vat_included":true,"evidence":"..."}],"obligations":[{"party":"buyer","kind":"payment","description":"...","amount":1500000,"deadline_days":30,"deadline_date":null}],"tax_notes":[{"kind":"vat_agent","payer":"buyer","legal_basis":"п. 3 ст. 161 НК РФ","amount":3278000,"quote":"..."}],"key_dates":{"payment_deadline":null},"confidence":{"document_type":0.95},"warnings":[]}"""

SYSTEM_PROMPT = _SYSTEM_PROMPT_TEMPLATE.replace("{tax_kinds}", ", ".join(TAX_NOTE_KINDS))


def build_user_prompt(
    text: str,
    *,
    anchors: dict | None = None,
    filename: str = "",
    doc_type_hint: str = "",
    page_count: int = 0,
) -> str:
    anchors = anchors or {}
    known: dict = {}
    if anchors.get("number"):
        known["document_number"] = anchors["number"]
    if anchors.get("cadastrals"):
        known["cadastral_numbers"] = anchors["cadastrals"]
    if anchors.get("inns"):
        known["inn"] = {k: ("valid" if v else "invalid_checksum") for k, v in anchors["inns"].items()}
    if anchors.get("ogrns"):
        known["ogrn"] = {k: ("valid" if v else "invalid_checksum") for k, v in anchors["ogrns"].items()}
    if anchors.get("amounts"):
        known["amounts"] = {k: str(v) for k, v in anchors["amounts"].items()}
    if anchors.get("property_address"):
        known["property_address"] = anchors["property_address"]
    if anchors.get("type_hint"):
        known["type_hint"] = anchors["type_hint"]

    header = [
        f"Файл: {filename or 'без имени'}",
        f"Страниц: {page_count or '?'}",
    ]
    if doc_type_hint:
        header.append(f"Подсказка классификатора: {doc_type_hint}")

    # Static instruction first (identical on every call, so it stays in the
    # server's prompt cache), then the document, then everything that changes
    # per request (file name, page count, classifier hint, anchors).
    parts = [
        "Структурируй документ и верни JSON строго по схеме из системного сообщения.\n"
        "Ниже — весь OCR-текст между маркерами <<< и >>>, затем метаданные запроса."
        "\n\nТекст документа:\n<<<\n" + text + "\n>>>",
    ]
    tail = ["Метаданные запроса (не часть документа):\n" + "\n".join(header)]
    if known:
        tail.append(
            "Детерминированно извлечено (проверь и используй, но не противоречь тексту):\n"
            + json.dumps(known, ensure_ascii=False, separators=(",", ":"))
        )
    return "\n\n".join(parts + tail)


def truncate_for_model(text: str, limit: int = 28000) -> tuple[str, bool]:
    """Keep head and tail — parties and requisites live at both ends."""
    if len(text) <= limit:
        return text, False
    head = int(limit * 0.7)
    tail = limit - head
    return text[:head] + "\n...[фрагмент опущен]...\n" + text[-tail:], True
