"""Текстовые файлы: текст уже внутри, Tesseract их не читает.

OCR-узел — это Tesseract, он работает с изображениями. Если отправить ему .txt,
он честно отвечает «готово» с пустым текстом, и дальше документ проходит весь
конвейер пустым: классификация unknown, ни одного участника, ни одного поля.
Именно так вели себя выписки, загруженные текстом.

Поэтому текстовые форматы читаем сами, а в OCR-узел не ходим вовсе.
"""

from __future__ import annotations

from pathlib import Path

#: Форматы, где содержимое файла и есть текст документа.
TEXT_SUFFIXES: frozenset[str] = frozenset({".txt", ".md", ".csv", ".tsv", ".log", ".json"})

#: Порядок проб: utf-8-sig (BOM из «Сохранить как…» в Windows), utf-8, затем
#: cp1251 — выписки и справки из госорганов часто приходят в нём.
_ENCODINGS: tuple[str, ...] = ("utf-8-sig", "utf-8", "cp1251")


def is_text_file(filename: str | None) -> bool:
    """True, если файл надо читать как текст, а не распознавать."""
    return Path(filename or "").suffix.lower() in TEXT_SUFFIXES


def native_text(content: bytes, filename: str | None) -> str | None:
    """Текст файла или None, если файл не текстовый либо текста в нём нет.

    None означает «не наш случай»: вызывающий код отправляет файл в OCR, как раньше.
    Пустой результат — тоже None: пустой документ разбирать нечего.
    """
    if not content or not is_text_file(filename):
        return None
    for encoding in _ENCODINGS:
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError:
            continue
        return text if text.strip() else None
    # Ни одна кодировка не подошла — берём utf-8 с заменой, чтобы документ
    # всё-таки дошёл до оператора, а не превратился в «пустой».
    text = content.decode("utf-8", errors="replace")
    return text if text.strip() else None
