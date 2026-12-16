#!/usr/bin/env python3
"""Latin-only UI strings left in the RealtorOS panel.

Three signals, all heuristics to be reviewed by eye:
  1. text inside JSX:            >Some English text<
  2. literals of UI props:       label="…", title='…', placeholder="…"
  3. raw API codes rendered:     {status}, {stage}, {a.type}, {p.status}, {state}

A candidate is ignored when all of its Latin tokens are allowlisted identifiers
(brand, formats, protocol names) — add new legitimate ones to ALLOW instead of
silencing a whole file.

Usage:  python3 latin-ui-strings.py [frontend_root]   (default: ./frontend)
Exit:   1 while anything outside the allowlist remains, 0 when clean (CI-friendly).
"""

from __future__ import annotations

import collections
import os
import re
import sys

ROOT = sys.argv[1] if len(sys.argv) > 1 else "frontend"
SKIP_DIRS = {"node_modules", ".next", "out", "dist", ".git", "tests", "generated"}

LAT = re.compile(r"[A-Za-z]")
CYR = re.compile(r"[А-Яа-яЁё]")
JSX_TEXT = re.compile(r"(?<!=)>\s*([A-Za-z][A-Za-z0-9 №.,:/()&'’\-\[\]%]{2,})\s*<(?!/)")
PROP_LIT = re.compile(
    r"\b(label|title|placeholder|aria-label|alt|tooltip|header|description|text)"
    r"\s*[:=]\s*[\"']([^\"']{2,})[\"']"
)
RAW_CODE = re.compile(
    r"\{(?:[A-Za-z_$][\w$.\[\]]*\.)?"
    r"(status|state|stage|lifecycle_state|deal_stage|document_role|type|kind|role|"
    r"classification|confidence_level|risk_level|priority|severity)\}"
)

#: Latin tokens that are identifiers or formats, not untranslated interface text.
ALLOW = {
    "realtoros",
    "sha-256",
    "sha256",
    "ocr",
    "api",
    "url",
    "uuid",
    "http",
    "https",
    "pdf",
    "mime",
    "id",
    "inn",
    "ogrn",
    "kpp",
    "email",
    "e-mail",
    # Отраслевые аббревиатуры, которые в русском тексте остаются латиницей.
    "mcp",
    "llm",
    "sla",
    "crm",
    "api-ключ",
    "api-ключи",
    "api-ключей",
    "vin",
    "post-ocr",
    "workflow",
}

TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9\-_.]*")


def allowed(candidate: str) -> bool:
    """True when every Latin token in the candidate is an allowlisted identifier."""
    tokens = TOKEN.findall(candidate)
    return bool(tokens) and all(token.lower() in ALLOW for token in tokens)


def latin_only(candidate: str) -> bool:
    """True — только латиница; False — есть кириллица.

    Смешанные строки («Нарушения SLA») проверяются отдельно: кириллица в них есть,
    но латинское слово всё равно надо перевести или внести в ALLOW.
    """
    return bool(LAT.search(candidate)) and not CYR.search(candidate)


def mixed_with_latin_word(candidate: str) -> bool:
    """True, если в строке с кириллицей есть неразрешённое латинское слово."""
    if not (LAT.search(candidate) and CYR.search(candidate)):
        return False
    # «API-ключи» токенизируется как «API-» — отбрасываем хвостовые дефисы
    tokens = [t.strip("-_. ") for t in TOKEN.findall(candidate) if len(t) > 1]
    return any(t.lower() not in ALLOW for t in tokens if t)


def source_files(root: str):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if name.endswith((".tsx", ".ts")):
                yield os.path.join(dirpath, name)


def main() -> int:
    if not os.path.isdir(ROOT):
        print(f"нет каталога: {ROOT}", file=sys.stderr)
        return 2

    per_file: collections.Counter[str] = collections.Counter()
    samples: dict[str, list[tuple[str, str]]] = {"text": [], "prop": [], "code": []}

    for path in source_files(ROOT):
        try:
            body = open(path, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        rel = os.path.relpath(path, ROOT)
        for match in JSX_TEXT.finditer(body):
            value = match.group(1).strip()
            if (latin_only(value) or mixed_with_latin_word(value)) and not allowed(value):
                per_file[rel] += 1
                samples["text"].append((rel, value[:70]))
        for match in PROP_LIT.finditer(body):
            value = match.group(2).strip()
            # списки классов Tailwind попали в `text=`/`label=` по ошибке
            if re.search(r"\b(text|font|bg|px|py|rounded|border)-", value):
                continue
            if (latin_only(value) or mixed_with_latin_word(value)) and not allowed(value):
                per_file[rel] += 1
                samples["prop"].append((rel, value[:70]))
        for match in RAW_CODE.finditer(body):
            inner = match.group(0)
            before = body[max(0, match.start() - 24):match.start()]
            # `${res.status}` — код HTTP в сообщении об ошибке, не код состояния
            if match.start() and body[match.start() - 1] == "$":
                continue
            # осознанные случаи: подпись из словаря, вызов label(), сырой код
            # в подсказке (title=/aria-label=) — их и должен видеть оператор
            # key= — служебный атрибут React, оператор его не видит
            if inner.startswith(("{RU.", "{t(", "{label(")) or any(
                attr in before for attr in ("title=", "aria-label=", "key=")
            ):
                continue
            if "label(" in before:
                continue
            per_file[rel] += 1
            samples["code"].append((rel, inner))

    total = sum(per_file.values())
    print(f"файлов с латиницей: {len(per_file)}  |  вхождений: {total}")
    if not total:
        print("чисто: интерфейс полностью на русском")
        return 0

    print("\nТОП файлов:")
    for rel, count in per_file.most_common(15):
        print(f"  {count:4d}  {rel}")

    for kind, title in (
        ("code", "сырые коды API (проверить глазами)"),
        ("prop", "литералы пропсов"),
        ("text", "текст в JSX"),
    ):
        seen: list[str] = []
        for rel, value in samples[kind]:
            line = f"  {rel:45s} {value}"
            if line not in seen:
                seen.append(line)
        if seen:
            print(f"\n{title}:")
            print("\n".join(seen[:20]))

    print("\nДальше: заменить на подписи из lib/i18n/codes.ts / ru.ts;")
    print("новый легитимный идентификатор — в ALLOW этого скрипта, не молча.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
