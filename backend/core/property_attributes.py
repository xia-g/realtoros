"""Реестр характеристик объекта недвижимости.

Зачем реестр, если можно писать в `app.properties.attributes` что угодно: без
списка допустимых ключей мешок превращается в свалку — «cadastral_value»,
«кад. стоимость» и «cost_cadastral» окажутся тремя разными полями, а панель не
узнает, как их подписать и отформатировать.

Правила:
  * ключ — латиница в snake_case, ровно один смысл;
  * вид (kind) решает формат в панели: money, number, text, date, list, code;
  * group — блок в карточке объекта;
  * for_types — к каким типам объектов относится (пусто = ко всем).

Новый атрибут добавляется строкой сюда, миграция не нужна: колонка — jsonb.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Kind = Literal["money", "number", "text", "date", "list", "code"]


@dataclass(frozen=True)
class PropertyAttribute:
    """Одна характеристика: код, русская подпись, вид и блок карточки."""

    label: str
    kind: Kind
    group: str = "Прочее"
    for_types: tuple[str, ...] = ()


#: Допустимые характеристики объекта. Ключ — то, что лежит в attributes.
PROPERTY_ATTRIBUTES: dict[str, PropertyAttribute] = {
    # ── Площади и этажность (колонки есть, но документ может дать больше) ──
    "living_area": PropertyAttribute("Жилая площадь, м²", "number", "Площади"),
    "kitchen_area": PropertyAttribute("Площадь кухни, м²", "number", "Площади"),
    "floors_total": PropertyAttribute("Этажей в доме", "number", "Дом"),
    "build_year": PropertyAttribute("Год постройки", "number", "Дом"),
    "ceiling_height": PropertyAttribute("Высота потолков, м", "number", "Дом"),
    # ── Правовой статус ──
    "purpose": PropertyAttribute("Назначение", "text", "Объект"),
    "land_category": PropertyAttribute("Категория земель", "text", "Объект"),
    "permitted_use": PropertyAttribute("Вид разрешённого использования", "text", "Объект"),
    "cadastral_value": PropertyAttribute("Кадастровая стоимость", "money", "Стоимость"),
    "cadastral_value_date": PropertyAttribute("Дата оценки кадастровой стоимости", "date", "Стоимость"),
    "share": PropertyAttribute("Доля в праве", "text", "Права"),
    "right_registration_number": PropertyAttribute("Номер регистрации права", "text", "Права"),
    "right_registration_date": PropertyAttribute("Дата регистрации права", "date", "Права"),
    "right_kind": PropertyAttribute("Вид права", "text", "Права"),
    # В выписке поле подписано «Вид зарегистрированного права», и модель кладёт его
    # как right_type; оба ключа ведут к одной подписи, чтобы значение не висело
    # «без описания».
    "right_type": PropertyAttribute("Вид права", "text", "Права"),
    "encumbrances": PropertyAttribute("Обременения", "list", "Права"),
    "cadastral_quarter": PropertyAttribute("Кадастровый квартал", "code", "Объект"),
    "previous_cadastral_numbers": PropertyAttribute("Ранее присвоенные номера", "list", "Объект"),
    # Поля выписки ЕГРН, которые модель кладёт в attributes как есть.
    "base_document": PropertyAttribute("Документ-основание", "text", "Объект"),
    "cadastre_district": PropertyAttribute("Кадастровый округ", "code", "Объект"),
    "cadastre_number_assigned_date": PropertyAttribute("Дата присвоения кадастрового номера", "date", "Объект"),
    "name": PropertyAttribute("Наименование объекта", "text", "Объект"),
    "status": PropertyAttribute("Статус объекта", "text", "Объект"),
    # ── Транспорт ──
    "vin": PropertyAttribute("VIN", "code", "Транспорт", ("VEHICLE",)),
    "vehicle_make_model": PropertyAttribute("Марка и модель", "text", "Транспорт", ("VEHICLE",)),
    "year_of_manufacture": PropertyAttribute("Год выпуска", "number", "Транспорт", ("VEHICLE",)),
    "engine_number": PropertyAttribute("Номер двигателя", "code", "Транспорт", ("VEHICLE",)),
    "body_number": PropertyAttribute("Номер кузова", "code", "Транспорт", ("VEHICLE",)),
    "chassis_number": PropertyAttribute("Номер шасси", "code", "Транспорт", ("VEHICLE",)),
    "pts_series_number": PropertyAttribute("ПТС (серия и номер)", "text", "Транспорт", ("VEHICLE",)),
    "mileage_km": PropertyAttribute("Пробег, км", "number", "Транспорт", ("VEHICLE",)),
    "color": PropertyAttribute("Цвет", "text", "Транспорт", ("VEHICLE",)),
    # ── Оборудование ──
    "serial_number": PropertyAttribute("Серийный номер", "code", "Оборудование", ("EQUIPMENT",)),
    "manufacturer": PropertyAttribute("Производитель", "text", "Оборудование", ("EQUIPMENT",)),
    "model": PropertyAttribute("Модель", "text", "Оборудование", ("EQUIPMENT",)),
    "commissioning_year": PropertyAttribute("Год ввода в эксплуатацию", "number", "Оборудование", ("EQUIPMENT",)),
}


def is_known(key: str) -> bool:
    return key in PROPERTY_ATTRIBUTES


def label_for(key: str) -> str:
    """Русская подпись; незнакомый ключ отдаём как есть, чтобы не потерять."""
    attribute = PROPERTY_ATTRIBUTES.get(key)
    return attribute.label if attribute else key


def clean_attributes(raw: object) -> dict[str, object]:
    """Оставить годные характеристики и привести значения к виду для jsonb.

    Незнакомые ключи сохраняем: лучше показать их оператору как «прочее», чем
    выбросить данные из документа. Пустые значения не пишем вовсе.
    """
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, object] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            continue
        name = key.strip().lower().replace(" ", "_").replace("-", "_")
        if not name or name.startswith("_"):
            continue
        if value is None:
            continue
        if isinstance(value, str):
            text = value.strip()
            if not text:
                continue
            cleaned[name] = text
        elif isinstance(value, bool):
            cleaned[name] = value
        elif isinstance(value, (int, float)):
            cleaned[name] = value
        elif isinstance(value, (list, tuple)):
            items = [str(item).strip() for item in value if str(item or "").strip()]
            if items:
                cleaned[name] = items
        elif isinstance(value, dict):
            cleaned[name] = value
    return cleaned