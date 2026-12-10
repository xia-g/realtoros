# Identity Rules — Canonical Identity per Entity Type

> **Status:** Draft  
> **Date:** 2026-07-31  
> **Context:** Program C Wave A — ADR-051 companion  
> **Refs:** ADR-051 (Entity Resolution Contract), ADR-0007 (Pipeline), `docs/architecture/entity_resolution.md`

---

## 1. Overview

Identity Rules определяют, **что делает две записи одной и той же сущностью** в RealtorOS. Правила сформулированы как **детерминированные условия** для каждого entity type, с учётом российской специфики (ИНН, кадастровые номера, паспорта РФ, особенности русских ФИО).

Каждое правило состоит из:
1. **Canonical Identity** — комбинация признаков, однозначно идентифицирующая сущность
2. **Identity Signals** — атомарные сигналы с весом, методом сравнения и порогом
3. **Normalization Rules** — правила приведения значений к канонической форме
4. **Decision Matrix** — комбинации сигналов → уровень confidence → действие

---

## 2. Client Identity Rules

### 2.1 Canonical Identity

**Клиент (физическое лицо) однозначно идентифицируется:**
- ИНН (12 цифр) — первичный ключ для граждан РФ
- Паспорт РФ (серия + номер) — вторичный ключ
- Комбинация: телефон + ФИО (fuzzy match) — третичный ключ

### 2.2 Identity Signals

| # | Signal | Weight | Method | Threshold | Normalization |
|---|--------|--------|--------|-----------|---------------|
| S1 | **ИНН** (inn) | 0.40 | Exact | 1.00 | Удалить пробелы, оставить 12 цифр |
| S2 | **Паспорт** (series + number) | 0.30 | Exact | 1.00 | Удалить пробелы; серия (4 цифры) + номер (6 цифр) |
| S3 | **Телефон** (phone) | 0.20 | Exact (нормализованный) | 1.00 | +7, 8 → +7; удалить пробелы, скобки, дефисы |
| S4 | **ФИО** (full_name) | 0.25 | Fuzzy (trigram) | 0.75 | ё→е; lowercase; trim лишние пробелы |
| S5 | **Email** | 0.15 | Exact | 1.00 | lowercase; trim |
| S6 | **Telegram ID** | 0.15 | Exact | 1.00 | — |
| S7 | **Дата рождения** (birth_date) | 0.15 | Exact | 1.00 | ISO 8601 (YYYY-MM-DD) |
| S8 | **Адрес регистрации** | 0.10 | Fuzzy address | 0.70 | Нормализация сокращений (см. §6.1) |
| S9 | **ФИО+Дата рождения** | 0.35 | Composite | — | S4 ≥ 0.90 AND S7 exact → HIGH |

### 2.3 Normalization: ИНН

```python
def normalize_inn(inn: str) -> str:
    """Нормализация ИНН физического лица (12 цифр)."""
    digits = re.sub(r'\D', '', inn)
    if len(digits) != 12:
        return None  # invalid INN
    return digits
```

### 2.4 Normalization: Паспорт РФ

```python
def normalize_passport(series: str, number: str) -> tuple[str, str]:
    """Нормализация паспорта РФ: серия (4 цифры) + номер (6 цифр)."""
    series_clean = re.sub(r'\D', '', series)
    number_clean = re.sub(r'\D', '', number)

    if len(series_clean) != 4 or len(number_clean) != 6:
        return None, None

    return series_clean, number_clean
```

**Паттерны распознавания в OCR-тексте:**
- `4516 123456` — стандартный формат
- `45 16 123456` — с пробелом в серии
- `серия 4516 номер 123456` — с ключевыми словами
- `паспорт 4516 № 123456` — с символом номера

### 2.5 Normalization: Телефон

```python
def normalize_phone(phone: str) -> str:
    """Нормализация российского телефона: +7XXXXXXXXXX (11 цифр)."""
    digits = re.sub(r'\D', '', phone)

    # Убрать 8 в начале
    if digits.startswith('8') and len(digits) == 11:
        digits = '7' + digits[1:]

    # Добавить +7 если 10 цифр
    if len(digits) == 10:
        digits = '7' + digits

    if len(digits) != 11 or not digits.startswith('7'):
        return None

    return '+' + digits
```

**Паттерны:**
- `+7 (916) 123-45-67` → `+79161234567`
- `8 916 123 45 67` → `+79161234567`
- `89161234567` → `+79161234567`

### 2.6 Normalization: ФИО

```python
def normalize_full_name(name: str) -> str:
    """
    Нормализация ФИО для fuzzy matching.
    - ё → е
    - lowercase
    - удаление двойных пробелов
    - trim точек после инициалов
    """
    name = name.lower()
    name = name.replace('ё', 'е')
    name = re.sub(r'\s+', ' ', name).strip()
    # Удалить точки после одиночных букв (инициалы)
    name = re.sub(r'\b([а-яa-z])\.', r'\1', name)
    return name
```

**Примеры нормализации:**

| Исходное ФИО | Нормализованное |
|-------------|-----------------|
| Иванов Иван Иванович | иванов иван иванович |
| Иванов И.И. | иванов и и |
| ИВАНОВ ИВАН | иванов иван |
| Петров Пётр Сергеевич | петров петр сергеевич |
| Смирнова Анна | смирнова анна |
| Ivanov Ivan | ivanov ivan |

### 2.7 Fuzzy Name Scoring

```python
def score_fuzzy_name(extracted: str, existing: str) -> float:
    """
    Fuzzy matching ФИО с учётом российской специфики:
    - Инициалы vs полное имя
    - Gender variants (Смирнов/Смирнова)
    - OCR errors (одна-две буквы)
    """
    ext = normalize_full_name(extracted)
    exi = normalize_full_name(existing)

    # 1. Exact match after normalization
    if ext == exi:
        return 0.95

    # 2. Surname-only match (first word)
    ext_parts = ext.split()
    exi_parts = exi.split()
    if len(ext_parts) >= 1 and len(exi_parts) >= 1:
        if ext_parts[0] == exi_parts[0]:
            # Same surname, check given name
            if len(ext_parts) >= 2 and len(exi_parts) >= 2:
                if ext_parts[1][0] == exi_parts[1][0]:
                    # First initial matches (Иван vs И.)
                    return 0.85
            return 0.75  # Only surname matches

    # 3. Gender variant (Смирнов/Смирнова)
    ext_surname = ext_parts[0] if ext_parts else ""
    exi_surname = exi_parts[0] if exi_parts else ""
    if _gender_variant(ext_surname, exi_surname):
        return 0.80

    # 4. Trigram similarity (pg_trgm)
    trgm = trigram_similarity(ext, exi)
    if trgm >= 0.80:
        return trgm

    # 5. Levenshtein on surname only
    dist = levenshtein(ext_surname, exi_surname)
    if dist <= 1:
        return 0.70
    elif dist <= 2:
        return 0.55
    elif dist <= 3:
        return 0.40

    return max(trgm, 0.0)


def _gender_variant(surname1: str, surname2: str) -> bool:
    """Проверка gender-вариантов: Смирнов/Смирнова, Иванов/Иванова."""
    if not surname1 or not surname2:
        return False
    if surname1 == surname2:
        return False
    # Drop trailing 'а'/'я' for feminine → masculine
    if len(surname1) > 2 and surname1.endswith(('а', 'я')):
        masc = surname1[:-1]
        if masc == surname2:
            return True
    if len(surname2) > 2 and surname2.endswith(('а', 'я')):
        masc = surname2[:-1]
        if masc == surname1:
            return True
    return False
```

### 2.8 Decision Matrix — Client

| Комбинация сигналов | Уровень | Действие | Пример |
|---------------------|---------|----------|--------|
| S1 (ИНН) EXACT | **EXACT** | Auto-merge | ИНН `123456789012` найден в БД |
| S2 (Паспорт) EXACT | **EXACT** | Auto-merge | Паспорт `4516 123456` совпал |
| S3 (Телефон) EXACT + S4 (ФИО) ≥ 0.85 | **HIGH** | Auto-merge + notify | Телефон +7… + ФИО Иванов Иван vs Иванов И.И. |
| S4 (ФИО) ≥ 0.90 + S7 (Дата рождения) EXACT | **HIGH** | Auto-merge + notify | ФИО 0.92 + ДР `1985-03-15` |
| S3 (Телефон) EXACT only | **MEDIUM** | Human review | Телефон совпал, но ФИО разное (смена номера?) |
| S4 (ФИО) ≥ 0.85 only | **MEDIUM** | Human review | Только ФИО, без документов |
| S4 (ФИО) 0.60–0.84 | **LOW** | Human review + caution | Частичное совпадение ФИО |
| S8 (Адрес) only | **LOW** | Human review | Только адрес (низкая надёжность) |
| Ничего не совпало | **NONE** | New entity | Новый клиент |
| S3 → Client A, S4 → Client B | **MEDIUM** (conflict) | Human review | Телефон +7… у Иванова, а ФИО «Иванов» у Петрова |

**Пенальти за конфликт:**

```python
def apply_conflict_penalty(signals: list[MatchSignal]) -> float:
    """
    Если сигналы указывают на разных кандидатов:
    телефон → Client A, ФИО → Client B → конфликт.
    """
    candidate_ids = set(s.matched_entity_id for s in signals if s.matched_entity_id)
    if len(candidate_ids) > 1:
        return 0.70  # умножить combined confidence на 0.7
    return 1.0
```

---

## 3. Property Identity Rules

### 3.1 Canonical Identity

**Объект недвижимости однозначно идентифицируется:**
- Кадастровый номер — первичный ключ (уникален в пределах РФ)
- Комбинация: адрес + площадь + количество комнат — вторичный ключ

### 3.2 Identity Signals

| # | Signal | Weight | Method | Threshold | Normalization |
|---|--------|--------|--------|-----------|---------------|
| S1 | **Кадастровый номер** (cadastral_number) | 0.60 | Exact (нормализованный) | 1.00 | Удалить `:`, пробелы → чистые цифры |
| S2 | **Адрес** (address) | 0.30 | Fuzzy + Embedding | 0.70 / 0.85 | Развернуть сокращения (ул.→улица) |
| S3 | **Площадь** (area_total) | 0.15 | Numeric tolerance | ≤ 5% | Округлить до 1 знака после запятой |
| S4 | **Комнаты** (rooms) | 0.10 | Exact | 1.00 | Привести к integer |
| S5 | **Владелец** (owner_id) | 0.15 | Client match | — | Делегировать в Client resolution |
| S6 | **Площадь + Комнаты** (composite) | 0.20 | Composite | — | S3 AND S4 → усиленный сигнал |
| S7 | **Адрес + Площадь + Комнаты** (composite) | 0.40 | Composite | — | S2 ≥ 0.85 AND S3 OK AND S4 OK → HIGH |

### 3.3 Normalization: Кадастровый номер

```python
def normalize_cadastral(cadastral: str) -> str:
    """
    Нормализация кадастрового номера: удалить всё кроме цифр.
    77:01:0004545:1234 → 770100045451234
    77:01:4545:1234 → 770145451234 (старый формат, 4 группы)
    """
    digits = re.sub(r'\D', '', cadastral)
    if len(digits) < 10 or len(digits) > 20:
        return None
    return digits
```

**Паттерны в OCR:**
- `77:01:0004545:1234` — стандартный (XX:XX:XXXXXX:XXXX)
- `77:01:4545:1234` — старый формат
- `77 01 0004545 1234` — с пробелами вместо двоеточий
- `кадастровый номер 77:01:0004545:1234` — с префиксом

### 3.4 Normalization: Адрес

```python
ADDRESS_ABBREVIATIONS = {
    r'\bг\.?\b': 'город',
    r'\bул\.?\b': 'улица',
    r'\bд\.?\b': 'дом',
    r'\bкв\.?\b': 'квартира',
    r'\bстр\.?\b': 'строение',
    r'\bкорп\.?\b': 'корпус',
    r'\bобл\.?\b': 'область',
    r'\bр-н\b': 'район',
    r'\bпл\.?\b': 'площадь',
    r'\bпр-т\b': 'проспект',
    r'\bпр\.?\b': 'проспект',
    r'\bбульв\.?\b': 'бульвар',
    r'\bпер\.?\b': 'переулок',
    r'\bнаб\.?\b': 'набережная',
    r'\bш\.?\b': 'шоссе',
    r'\bпос\.?\b': 'посёлок',
    r'\bдер\.?\b': 'деревня',
    r'\bмкр\.?\b': 'микрорайон',
    r'\bжк\s': 'жилой комплекс ',
}

def normalize_address(address: str) -> str:
    """Нормализация российского адреса для fuzzy matching."""
    result = address.lower().replace('ё', 'е')
    for pattern, replacement in ADDRESS_ABBREVIATIONS.items():
        result = re.sub(pattern, replacement, result)
    result = re.sub(r'\s+', ' ', result).strip()
    return result
```

**Примеры:**

| Исходный адрес | Нормализованный |
|---------------|-----------------|
| г. Москва, ул. Ленина, д. 5, кв. 10 | город москва, улица ленина, дом 5, квартира 10 |
| Москва, Ленина 5-10 | москва, ленина 5-10 |
| МО, г. Химки, мкр. Сходня | мо, город химки, микрорайон сходня |
| СПб, Невский пр-т, д. 100 | спб, невский проспект, дом 100 |

### 3.5 Numeric Tolerance: Площадь

```python
def score_area_tolerance(extracted: float, existing: float, tolerance: float = 0.05) -> float:
    """
    Numeric tolerance для площади.
    54.2 vs 54.0 → разница 0.37% → OK (score ~0.99)
    54.2 vs 50.0 → разница 8.4% → выше tolerance → 0.0
    """
    if existing == 0:
        return 0.0
    diff = abs(extracted - existing) / max(existing, 0.01)
    if diff <= tolerance:
        return 1.0 - (diff / tolerance) * 0.3  # 1.0 down to 0.70 at tolerance
    return 0.0
```

### 3.6 Decision Matrix — Property

| Комбинация сигналов | Уровень | Действие | Пример |
|---------------------|---------|----------|--------|
| S1 (Кадастровый) EXACT | **EXACT** | Auto-merge | `77:01:0004545:1234` найден |
| S2 (Адрес) ≥ 0.85 + S6 (Площадь+Комнаты) OK | **HIGH** | Auto-merge + notify | Ленина 5, 54.2 m², 2 rooms |
| S2 (Адрес) ≥ 0.85 only | **MEDIUM** | Human review | Только адрес (разная площадь?) |
| S2 (Адрес) 0.70–0.84 + S3 (Площадь) OK | **MEDIUM** | Human review | Похожий адрес, та же площадь |
| S3 (Площадь) + S4 (Комнаты) OK, адрес не совпал | **LOW** | Human review + caution | Совпадает планировка, разный адрес |
| S1 (Кадастровый) → Prop A, S2 (Адрес) → Prop B | **MEDIUM** (conflict) | Human review | Переезд? Ошибка в кадастре? |

---

## 4. Organization Identity Rules

### 4.1 Canonical Identity

**Организация (юридическое лицо) однозначно идентифицируется:**
- ИНН (10 цифр для ЮЛ) — первичный ключ
- ОГРН (13 цифр) — вторичный ключ
- Наименование (fuzzy match) — третичный ключ (для случаев без ИНН)

### 4.2 Identity Signals

| # | Signal | Weight | Method | Threshold | Normalization |
|---|--------|--------|--------|-----------|---------------|
| S1 | **ИНН** (inn) | 0.50 | Exact | 1.00 | Удалить пробелы, оставить 10 цифр |
| S2 | **ОГРН** (ogrn) | 0.30 | Exact | 1.00 | Удалить пробелы, оставить 13 цифр |
| S3 | **Наименование** (name) | 0.25 | Fuzzy (trigram) | 0.80 | Развернуть орг. формы (ООО, АО и т.д.) |
| S4 | **Юридический адрес** | 0.15 | Fuzzy address | 0.70 | Address normalization (§6.1) |
| S5 | **КПП** (kpp) | 0.10 | Exact | 1.00 | 9 цифр — дополнительный признак для филиалов |
| S6 | **ИНН + Наименование** (composite) | 0.55 | Composite | — | S1 EXACT AND S3 ≥ 0.80 → EXACT |

### 4.3 Normalization: ИНН (ЮЛ)

```python
def normalize_inn_org(inn: str) -> str:
    """Нормализация ИНН юридического лица (10 цифр)."""
    digits = re.sub(r'\D', '', inn)
    if len(digits) != 10:
        return None
    return digits
```

### 4.4 Normalization: ОГРН

```python
def normalize_ogrn(ogrn: str) -> str:
    """Нормализация ОГРН (13 цифр)."""
    digits = re.sub(r'\D', '', ogrn)
    if len(digits) != 13:
        return None
    return digits
```

### 4.5 Normalization: Наименование организации

```python
ORG_FORM_ABBREVIATIONS = {
    r'\bооо\b': 'общество с ограниченной ответственностью',
    r'\bао\b': 'акционерное общество',
    r'\bпао\b': 'публичное акционерное общество',
    r'\bзао\b': 'закрытое акционерное общество',
    r'\bнао\b': 'непубличное акционерное общество',
    r'\bгбу\b': 'государственное бюджетное учреждение',
    r'\bмбоу\b': 'муниципальное бюджетное общеобразовательное учреждение',
    r'\bип\b': 'индивидуальный предприниматель',
    r'\bнко\b': 'некоммерческая организация',
    r'\bтсж\b': 'товарищество собственников жилья',
    r'\bжск\b': 'жилищно-строительный кооператив',
}

def normalize_org_name(name: str) -> str:
    """
    Нормализация наименования организации.
    ООО «Ромашка» → общество с ограниченной ответственностью ромашка
    """
    result = name.lower().replace('ё', 'е')
    # Удалить кавычки
    result = result.replace('«', '').replace('»', '').replace('"', '')
    for pattern, replacement in ORG_FORM_ABBREVIATIONS.items():
        result = re.sub(pattern, replacement, result)
    result = re.sub(r'\s+', ' ', result).strip()
    return result
```

**Примеры:**

| Исходное наименование | Нормализованное |
|----------------------|-----------------|
| ООО «Ромашка» | общество с ограниченной ответственностью ромашка |
| АО «Сбербанк» | акционерное общество сбербанк |
| ПАО Газпром | публичное акционерное общество газпром |
| ИП Соколова И.Ю. | индивидуальный предприниматель соколова и.ю. |

### 4.6 Decision Matrix — Organization

| Комбинация сигналов | Уровень | Действие | Пример |
|---------------------|---------|----------|--------|
| S1 (ИНН) EXACT | **EXACT** | Auto-merge | ИНН `7707083893` найден |
| S2 (ОГРН) EXACT | **EXACT** | Auto-merge | ОГРН `1027700132195` найден |
| S3 (Наименование) ≥ 0.90 | **HIGH** | Auto-merge + notify | ООО «Ромашка» vs ООО Ромашка |
| S3 (Наименование) 0.80–0.89 | **MEDIUM** | Human review | Частичное совпадение названия |
| S3 (Наименование) ≥ 0.80 + S5 (КПП) EXACT | **HIGH** | Auto-merge + notify | Тот же филиал |
| S1 (ИНН) EXACT, но разные КПП | **MEDIUM** | Human review | Разные филиалы одной организации — merge? |
| Ничего не совпало | **NONE** | New entity | Новая организация |

---

## 5. Deal Identity Rules

### 5.1 Canonical Identity

**Deal НЕ имеет естественного уникального ключа.** Вместо этого используется **canonical bridge** через document_id:

- Один документ → одна сделка (promoted_deal_id)
- Два документа → одна сделка (если property_id + client_ids + дата совпадают)

### 5.2 Identity Signals

| # | Signal | Weight | Method | Threshold | Normalization |
|---|--------|--------|--------|-----------|---------------|
| S1 | **document_id** (canonical bridge) | 0.50 | Exact | 1.00 | — |
| S2 | **property_id + client_ids** (composite) | 0.35 | Exact composite | 1.00 | Все ID должны совпасть |
| S3 | **start_date** | 0.15 | Exact ± 7 дней | — | ISO 8601 |
| S4 | **deal_type + price** (composite) | 0.15 | Type exact + Price tolerance 10% | — | — |
| S5 | **document_id + property_id** (composite) | 0.55 | Bridge + Property | — | S1 AND S2 property → EXACT |

### 5.3 Decision Matrix — Deal

| Комбинация сигналов | Уровень | Действие | Пример |
|---------------------|---------|----------|--------|
| S1 (document_id) EXACT | **EXACT** | Auto-merge | Тот же документ → та же сделка |
| S2 (property + all clients) EXACT + S3 (date ± 7d) | **HIGH** | Auto-merge + notify | Те же стороны, тот же объект, близкая дата |
| S2 (property + partial clients) | **MEDIUM** | Human review | Тот же объект, другие стороны |
| S1 (document_id) EXACT but S2 different | **MEDIUM** (conflict) | Human review | Документ привязан к разным сделкам |
| Ничего не совпало | **NONE** | New entity | Новая сделка |

**Важно:** Deal resolution имеет специальную merge strategy — **no_automerge**. Даже при EXACT confidence, изменения в deal применяются только через manual API (`POST /deals/{id}/advance`). Resolution только **связывает** документы со сделкой, но не модифицирует саму сделку.

---

## 6. Shared Normalization Rules

### 6.1 Russian Address Normalization

```python
ADDRESS_REPLACEMENTS = [
    # City/town prefixes
    (r'\bг\.?\s*', 'город '),
    (r'\bгор\.?\s*', 'город '),
    (r'\bпос\.?\s*', 'посёлок '),
    (r'\bдер\.?\s*', 'деревня '),
    (r'\bс\.\s*', 'село '),
    (r'\bпгт\.?\s*', 'посёлок городского типа '),

    # Street types
    (r'\bул\.?\s*', 'улица '),
    (r'\bпр-т\.?\s*', 'проспект '),
    (r'\bпр\.?\s*', 'проспект '),
    (r'\bпер\.?\s*', 'переулок '),
    (r'\bнаб\.?\s*', 'набережная '),
    (r'\bбульв\.?\s*', 'бульвар '),
    (r'\bпл\.?\s*', 'площадь '),
    (r'\bш\.?\s*', 'шоссе '),
    (r'\bпр-д\.?\s*', 'проезд '),
    (r'\bтуп\.?\s*', 'тупик '),

    # Building parts
    (r'\bд\.?\s*', 'дом '),
    (r'\bкв\.?\s*', 'квартира '),
    (r'\bстр\.?\s*', 'строение '),
    (r'\bкорп\.?\s*', 'корпус '),
    (r'\bлит\.?\s*', 'литера '),
    (r'\bпом\.?\s*', 'помещение '),
    (r'\bэт\.?\s*', 'этаж '),
    (r'\bпод\.?\s*', 'подъезд '),

    # Regions
    (r'\bобл\.?\s*', 'область '),
    (r'\bр-н\.?\s*', 'район '),
    (r'\bресп\.?\s*', 'республика '),
    (r'\bао\.?\s*', 'автономный округ '),
    (r'\bкрай\.?\s*', 'край '),

    # Micro-geography
    (r'\bмкр\.?\s*', 'микрорайон '),
    (r'\bжк\s+', 'жилой комплекс '),
    (r'\bснт\.?\s*', 'садовое некоммерческое товарищество '),
    (r'\bднп\.?\s*', 'дачное некоммерческое партнёрство '),
    (r'\bднт\.?\s*', 'дачное некоммерческое товарищество '),
]

def normalize_address_full(address: str) -> str:
    """Полная нормализация российского адреса."""
    result = address.lower().replace('ё', 'е')
    for pattern, replacement in ADDRESS_REPLACEMENTS:
        result = re.sub(pattern, replacement, result)
    # Remove commas, multiple spaces
    result = re.sub(r'[,]+', ' ', result)
    result = re.sub(r'\s+', ' ', result).strip()
    return result
```

### 6.2 Trigram Similarity

Используется PostgreSQL `pg_trgm` для fuzzy matching. Пороги:

| Тип поля | Порог | Интерпретация |
|----------|-------|---------------|
| ФИО | 0.75 | Высокое сходство (OCR-варианты, инициалы) |
| ФИО | 0.60 | Среднее сходство (частичное совпадение) |
| Адрес | 0.70 | Высокое сходство (разные сокращения) |
| Адрес | 0.50 | Среднее сходство (пропущены части адреса) |
| Наименование организации | 0.80 | Высокое сходство (орг. форма + название) |
| Наименование организации | 0.65 | Среднее сходство |

### 6.3 Embedding Similarity (Stage 3)

Модель: `intfloat/multilingual-e5-small` (384d), pgvector cosine distance.

| Entity Type | Embedding Text | Порог |
|-------------|---------------|-------|
| Client | `full_name + ' ' + ' '.join(tags or [])` | 0.85 |
| Property | `address + ' ' + property_type + ' ' + str(area_total)` | 0.85 |
| Organization | `name + ' ' + (legal_address or '')` | 0.85 |
| Deal | Не используется (составная сущность) | — |

---

## 7. Conflict Resolution

### 7.1 Conflict Detection

Конфликт возникает, когда сигналы указывают на **разных кандидатов**:

```python
def detect_conflict(signals: list[MatchSignal]) -> ConflictInfo | None:
    """
    Детектирует конфликт: сигналы указывают на разных кандидатов.
    """
    candidate_signals: dict[UUID, list[MatchSignal]] = {}
    for s in signals:
        if s.matched_entity_id:
            candidate_signals.setdefault(s.matched_entity_id, []).append(s)

    if len(candidate_signals) <= 1:
        return None

    # Sort by total weight
    ranked = sorted(
        candidate_signals.items(),
        key=lambda x: sum(s.confidence for s in x[1]),
        reverse=True,
    )

    return ConflictInfo(
        primary=ranked[0][0],
        primary_weight=sum(s.confidence for s in ranked[0][1]),
        secondary=ranked[1][0] if len(ranked) > 1 else None,
        secondary_weight=sum(s.confidence for s in ranked[1][1]) if len(ranked) > 1 else 0.0,
        conflicting_fields=list(set(
            s.field_path for s in signals if s.field_path
        )),
    )
```

### 7.2 Conflict Resolution Strategies

| Ситуация | Стратегия | Обоснование |
|----------|-----------|-------------|
| Телефон → Client A, ФИО → Client B | Human review | Возможна смена номера или общий телефон |
| Паспорт → Client A, ФИО → Client B | Human review | Высокий приоритет — ошибка в паспортных данных |
| ИНН → Client A, ФИО → Client B | Downgrade до MEDIUM | ИНН — сильный идентификатор, но возможно два человека с одним ИНН? |
| Кадастровый → Property A, Адрес → Property B | Human review | Ошибка в кадастре или адресе |
| ИНН → Org A, Наименование → Org B | ИНН побеждает (EXACT→HIGH) | ИНН уникален для ЮЛ |
| document_id → Deal A, property+clients → Deal B | Human review | Документ мог быть привязан к неверной сделке |

---

## 8. Combined Confidence Formula

```python
def combined_confidence(signals: list[MatchSignal]) -> float:
    """
    Комбинированная уверенность из независимых сигналов.

    Формула:
        combined = 1.0 - Π(1.0 - w_i)

    где w_i = signal.weight × signal.confidence

    Применяется penalty за конфликт (×0.7) и бонус за множественные сигналы.
    """
    if not signals:
        return 0.0

    # Сгруппировать сигналы по candidate
    candidate_weights: dict[UUID, float] = {}
    for s in signals:
        cid = s.matched_entity_id or uuid.uuid4()  # new entity → unique id
        w = s.weight * s.confidence
        candidate_weights[cid] = 1.0 - (1.0 - candidate_weights.get(cid, 0)) * (1.0 - w)

    # Лучший candidate
    best = max(candidate_weights.values())

    # Multi-signal bonus
    if len(signals) >= 2:
        # Два независимых сигнала → slight boost
        unique_signal_types = set(s.signal_type for s in signals)
        if len(unique_signal_types) >= 2:
            best = min(best + 0.05, 0.99)

    return round(best, 3)
```

---

## 9. Mapping to Confidence Levels

```python
def to_confidence_level(confidence: float, has_conflict: bool) -> Level:
    """Маппинг числовой уверенности на дискретный уровень."""
    if has_conflict:
        # Конфликт всегда downgrade минимум до MEDIUM
        if confidence >= 0.80:
            return Level.MEDIUM
        else:
            return Level.LOW

    if confidence >= 0.95:
        return Level.EXACT
    elif confidence >= 0.80:
        return Level.HIGH
    elif confidence >= 0.50:
        return Level.MEDIUM
    elif confidence >= 0.20:
        return Level.LOW
    else:
        return Level.NONE
```
