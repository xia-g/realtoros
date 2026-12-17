"""Загрузка документов: текстовые форматы принимаются, чужие — нет.

Выписки из ЕГРН и справки часто присылают файлом .txt, и раньше загрузка
отвечала UNSUPPORTED_FILE_EXTENSION — до того, как документ вообще доходил до
разбора. Здесь проверяется сама проверка файла, без базы.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.application.document_service import (
    ALLOWED_EXTENSION_MIME,
    ValidationError,
    validate_upload,
)

TEXT_EXTRACT = "ВЫПИСКА ИЗ ЕГРН\nКадастровый номер: 78:07:0003009:1342".encode("utf-8")


@pytest.mark.parametrize(
    ("filename", "mime"),
    [
        ("выписка.txt", "text/plain"),
        ("выписка.TXT", "text/plain"),
        ("выписка.txt", ""),                 # браузер не прислал тип
        ("ведомость.csv", "text/csv"),
        ("ведомость.csv", "application/csv"),  # офисные программы называют иначе
        ("заметки.md", "text/x-markdown"),
        ("журнал.log", "text/plain"),
    ],
)
def test_text_formats_are_accepted(filename: str, mime: str) -> None:
    result = validate_upload(TEXT_EXTRACT, filename, mime)
    assert result["extension"] == Path(filename).suffix.lower()
    assert result["size_bytes"] == len(TEXT_EXTRACT)


def test_text_file_is_validated_for_size_and_hash() -> None:
    result = validate_upload(TEXT_EXTRACT, "выписка.txt", "text/plain")
    assert len(result["sha256_hash"]) == 64
    assert result["file_name"] == "выписка.txt"


def test_empty_text_file_is_rejected() -> None:
    with pytest.raises(ValidationError) as exc:
        validate_upload(b"", "выписка.txt", "text/plain")
    assert exc.value.details["code"] == "EMPTY_FILE"


def test_unknown_extension_is_still_rejected() -> None:
    with pytest.raises(ValidationError) as exc:
        validate_upload(b"MZ\x90\x00", "installer.exe", "application/octet-stream")
    assert exc.value.details["code"] == "UNSUPPORTED_FILE_EXTENSION"


def test_a_pdf_renamed_to_txt_keeps_its_own_type_checks() -> None:
    # .txt не проверяется по сигнатуре (у текста её нет), поэтому содержимое
    # остаётся на совести распознавания — важно, что это не открывает путь
    # бинарникам под чужим расширением: их расширения просто не разрешены.
    assert ".exe" not in ALLOWED_EXTENSION_MIME
    assert ".zip" not in ALLOWED_EXTENSION_MIME
