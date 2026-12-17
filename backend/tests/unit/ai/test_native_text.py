"""Текстовые файлы читаются без OCR: иначе документ проходит конвейер пустым."""

from __future__ import annotations

import pytest

from backend.core.native_text import is_text_file, native_text


@pytest.mark.parametrize("name", ["выписка.txt", "act.MD", "data.csv", "x.tsv", "log.log", "a.json"])
def test_text_formats_are_recognised(name: str) -> None:
    assert is_text_file(name) is True


@pytest.mark.parametrize("name", ["дкп.pdf", "scan.jpg", "doc.docx", "book.xlsx", "", None])
def test_binary_and_unknown_formats_are_not(name: str | None) -> None:
    assert is_text_file(name) is False
    assert native_text(b"\x00\x01binary", name) is None


def test_utf8_text_is_returned_as_is() -> None:
    body = "ВЫПИСКА ИЗ ЕГРН\nПравообладатель: Шульгина Ирина Юрьевна".encode("utf-8")
    assert native_text(body, "выписка.txt") == body.decode("utf-8")


def test_utf8_with_bom_is_decoded_without_the_marker() -> None:
    # «Сохранить как…» в Windows ставит BOM — он не должен попасть в документ.
    body = "\ufeffКадастровый номер: 78:07:0003009:1342".encode("utf-8")
    assert native_text(body, "выписка.txt") == "Кадастровый номер: 78:07:0003009:1342"


def test_cp1251_is_decoded() -> None:
    # Выписки из госорганов часто приходят в cp1251.
    body = "НЕЖИЛОЕ ПОМЕЩЕНИЕ, площадь 218,7".encode("cp1251")
    assert native_text(body, "act.txt") == "НЕЖИЛОЕ ПОМЕЩЕНИЕ, площадь 218,7"


def test_empty_or_whitespace_file_is_not_text() -> None:
    assert native_text(b"", "a.txt") is None
    assert native_text(b"   \n\t\n", "a.txt") is None


def test_undecodable_bytes_still_reach_the_operator() -> None:
    # Лучше показать документ с заменами, чем молча получить «пустой».
    text = native_text(b"\xff\xfe\x00\xd0abc", "a.txt")
    assert text is not None and "abc" in text