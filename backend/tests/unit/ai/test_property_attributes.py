"""Реестр характеристик объекта и очистка значений для jsonb."""

from __future__ import annotations

from backend.core.property_attributes import (
    PROPERTY_ATTRIBUTES,
    clean_attributes,
    is_known,
    label_for,
)


def test_known_attribute_has_russian_label():
    assert label_for("cadastral_value") == "Кадастровая стоимость"
    assert is_known("cadastral_value") is True


def test_unknown_attribute_keeps_its_key():
    # Незнакомый ключ не выбрасываем: лучше показать оператору, чем потерять
    # данные из документа.
    assert label_for("some_new_field") == "some_new_field"
    assert is_known("some_new_field") is False


def test_clean_drops_empty_values_and_normalises_keys():
    cleaned = clean_attributes(
        {
            "  VIN ": "XTA21099",
            "engine number": "  ",
            "mileage-km": 120000,
            "encumbrances": ["ипотека", "", "  "],
            "empty_list": [],
            "none": None,
            "": "мусор",
        }
    )
    assert cleaned == {"vin": "XTA21099", "mileage_km": 120000, "encumbrances": ["ипотека"]}


def test_clean_ignores_non_dict():
    assert clean_attributes(None) == {}
    assert clean_attributes(["vin"]) == {}


def test_registry_kinds_are_known_values():
    allowed = {"money", "number", "text", "date", "list", "code"}
    assert {attr.kind for attr in PROPERTY_ATTRIBUTES.values()} <= allowed


def test_egrn_extract_attributes_are_described():
    for key in (
        "base_document",
        "cadastre_district",
        "cadastre_number_assigned_date",
        "name",
        "status",
    ):
        assert is_known(key) is True


def test_vehicle_attributes_are_scoped_to_vehicle():
    assert "VEHICLE" in PROPERTY_ATTRIBUTES["vin"].for_types
    assert "VEHICLE" not in PROPERTY_ATTRIBUTES["cadastral_value"].for_types
