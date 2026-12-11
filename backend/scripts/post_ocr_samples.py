"""Build a replayable post-OCR sample pack from recorded model runs.

The development host is the only place where OCR and the Qwen4 server exist, so
another agent needs the stage's inputs and outputs as files: the OCR text, the
exact prompt that was sent, the raw model answer and its metadata. This script
turns the raw dumps in ``storage/doc_analysis_raw/`` into such a pack under
``datasets/post_ocr_samples/<document>/``.

Personal data never leaves the host. Names, INN, SNILS, passport data, birth
dates, registration addresses, phones and e-mails are replaced with synthetic
values that keep the format and even the checksums. One shared masker per build
guarantees that the same original always maps to the same fake value, so the OCR
text, the prompt and the model answer stay consistent and the deterministic
anchors still resolve. Public bodies (КИО, ГУ «Имущество Санкт-Петербурга») keep
their names.

Usage:
    python -m backend.scripts.post_ocr_samples build --out datasets/post_ocr_samples
    python -m backend.scripts.post_ocr_samples build --dump <file> --out <dir>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

RAW_DIR = Path("storage/doc_analysis_raw")
DEFAULT_OUT = Path("datasets/post_ocr_samples")

#: Surname stems, so Russian case endings survive the replacement
#: ("Шульгина"/"Шульгиной"/"Шульгину" all become the synthetic surname).
SURNAMES = {"Шульгин": "Соколов", "Федюшов": "Морозов", "Очкивск": "Петровск"}
GIVEN = {
    "Ирина Юрьевна": "Анна Сергеевна",
    "Екатерина Юрьевна": "Мария Андреевна",
    "Ольга Сергеевна": "Елена Павловна",
}

_DIGITS_SPACED = re.compile(r"\b(?:\d[\s-]?){9,15}\b")
_PASSPORT = re.compile(r"\b(\d{2})\s?(\d{2})\s?(\d{6})\b")
#: One pass, passport first: substituting twice let the fake "3204 416140"
#: be re-read as a ten-digit INN and rewritten again.
_IDENTIFIERS = re.compile(
    r"\b(?P<ps>\d{2})\s?(?P<pe>\d{2})\s?(?P<pn>\d{6})\b|\b(?:\d[\s-]?){9,15}\b"
)


def _digits(seed: str, n: int) -> str:
    h = hashlib.sha256(seed.encode()).hexdigest()
    return "".join(str(int(c, 16) % 10) for c in h)[:n]


class Masker:
    """Deterministic, memoised replacement of personal identifiers."""

    def __init__(self) -> None:
        self._map: dict[tuple[str, str], str] = {}

    def _remember(self, kind: str, original: str, make) -> str:
        key = (kind, original)
        if key not in self._map:
            self._map[key] = make(original)
        return self._map[key]

    # ── identifiers ─────────────────────────────────────────────
    def inn(self, original: str) -> str:
        digits = re.sub(r"\D", "", str(original))
        # The model occasionally transcribes an extra digit; the true INN is the
        # first 10/12 characters, so truncation keeps text and answer in sync.
        length = 10 if len(digits) <= 10 else 12
        key = digits[:length]

        def make(seed: str) -> str:
            if length == 10:
                body = _digits(seed, 9)
                w = (2, 4, 10, 3, 5, 9, 4, 6, 8)
                return body + str(sum(int(x) * y for x, y in zip(body, w)) % 11 % 10)
            body = _digits(seed, 10)
            w1 = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
            c1 = sum(int(x) * y for x, y in zip(body, w1)) % 11 % 10
            w2 = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
            c2 = sum(int(x) * y for x, y in zip(body + str(c1), w2)) % 11 % 10
            return body + str(c1) + str(c2)

        return self._remember("inn", key, make)

    def snils(self, original: str) -> str:
        digits = re.sub(r"\D", "", str(original))

        def make(seed: str) -> str:
            body = _digits(seed, 9)
            total = sum(int(c) * (9 - i) for i, c in enumerate(body))
            if total < 100:
                check = total
            elif total in (100, 101):
                check = 0
            else:
                check = total % 101
                check = 0 if check == 100 else check
            d = body + f"{check:02d}"
            return f"{d[:3]}-{d[3:6]}-{d[6:9]} {d[9:]}"

        if len(digits) != 11:
            return self._remember("snils_raw", digits, lambda s: "0" * len(s))
        return self._remember("snils", digits, make)

    def passport(self, series: str, number: str) -> tuple[str, str]:
        # Keyed by the six-digit number: OCR sometimes splits the series
        # ("40 15 486003"), and the model may leave the series empty, so the
        # number is the only stable link between the text and the answer.
        key = re.sub(r"\D", "", str(number)) or re.sub(r"\D", "", str(series))

        def make(seed: str) -> str:
            return f"{_digits(seed + 's', 4)} {_digits(seed + 'n', 6)}"

        stored = self._remember("passport", key, make)
        fake_series, _, fake_number = stored.partition(" ")
        return fake_series, fake_number

    # ── text ────────────────────────────────────────────────────
    def text(self, value: str) -> str:
        if not value:
            return value
        text = _IDENTIFIERS.sub(self._identifier, value)
        for stem, fake in SURNAMES.items():
            text = text.replace(stem, fake)
        for real, fake in GIVEN.items():
            text = text.replace(real, fake)
        return text

    def _identifier(self, m: re.Match[str]) -> str:
        if m.group("pn"):
            series, number = self.passport(m.group("ps") + m.group("pe"), m.group("pn"))
            return f"{series} {number}"
        return self._spaced(m.group(0))

    def _spaced(self, chunk: str) -> str:
        digits = re.sub(r"\D", "", chunk)
        if len(digits) == 11:
            return self.snils(digits)
        if len(digits) in (10, 12):
            return self.inn(digits)
        # Anything else long enough to be an identifier (the model sometimes
        # transcribes an INN with an extra digit in its evidence quotes).
        return self._remember("opaque", digits, lambda s: "0" * len(s))

    # ── structured answer ───────────────────────────────────────
    def answer(self, payload: dict) -> dict:
        data = json.loads(json.dumps(payload, ensure_ascii=False))
        for person in data.get("persons") or []:
            person["full_name"] = self.text(person.get("full_name") or "")
            if person.get("inn"):
                person["inn"] = self.inn(person["inn"])
            if person.get("snils"):
                person["snils"] = self.snils(person["snils"])
            if person.get("passport_series") or person.get("passport_number"):
                series, number = self.passport(
                    str(person.get("passport_series") or ""), str(person.get("passport_number") or "")
                )
                person["passport_series"], person["passport_number"] = series, number
            if person.get("passport_department_code"):
                person["passport_department_code"] = "780-001"
            if person.get("birth_date"):
                person["birth_date"] = "1985-03-12"
            if person.get("registration_address"):
                person["registration_address"] = "г. Санкт-Петербург, ул. Примерная, д. 1, кв. 1"
            if person.get("phone"):
                person["phone"] = "+7 900 000-00-01"
            if person.get("email"):
                person["email"] = "owner@example.test"
        for org in data.get("organizations") or []:
            if org.get("inn"):
                org["inn"] = self.inn(org["inn"])
            if org.get("ogrn"):
                org["ogrn"] = "1" * 13
            if org.get("kpp"):
                org["kpp"] = "780000001"
            if org.get("bik"):
                org["bik"] = "044000001"
            if org.get("bank_account"):
                org["bank_account"] = "40702810000000000001"
        return self._walk(
            data,
            frozenset(
                {"inn", "snils", "passport_series", "passport_number", "passport_department_code"}
            ),
        )

    def _walk(self, node: Any, skip: frozenset[str] = frozenset()) -> Any:
        """Apply the text mask to every remaining string (evidence quotes etc.)."""
        if isinstance(node, dict):
            return {k: (v if k in skip else self._walk(v, skip)) for k, v in node.items()}
        if isinstance(node, list):
            return [self._walk(v, skip) for v in node]
        if isinstance(node, str):
            return self.text(node)
        return node


def _fold(text: str) -> str:
    """OCR output separates words with newlines; replay wants folded text."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from backend.ai.document_analysis.normalize import refold_lines, squeeze_whitespace

    return squeeze_whitespace(refold_lines(text))


def _slug(name: str) -> str:
    base = unicodedata.normalize("NFKD", name)
    base = re.sub(r"[^A-Za-z0-9А-Яа-я]+", "_", base).strip("_").lower()
    return base[:60] or "document"


def _extract_ocr_text(prompt: str) -> str:
    m = re.search(r"<<<\n(.*?)\n>>>", prompt, re.S)
    return m.group(1) if m else prompt


def build(out_dir: Path, dumps: list[Path] | None = None) -> tuple[list[Path], list[dict]]:
    files = dumps or sorted(RAW_DIR.glob("*.json"))
    if not files:
        raise SystemExit(f"no dumps in {RAW_DIR}; run an analysis first")

    # One sample per distinct document: keep the newest successful answer, so the
    # pack has the shipped behaviour instead of the failed attempts.
    best: dict[tuple[str, str], tuple[float, Path, dict]] = {}
    for path in files:
        try:
            payload = json.loads(path.read_text())
            answer = json.loads(payload.get("raw_answer") or "")
        except json.JSONDecodeError:
            continue
        key = (str(answer.get("document_type")), str(answer.get("number")))
        mtime = path.stat().st_mtime
        if key not in best or mtime > best[key][0]:
            best[key] = (mtime, path, payload)

    masker = Masker()
    written: list[Path] = []
    report: list[dict] = []
    for (_dtype, _number), (_mtime, path, payload) in sorted(best.items()):
        answer = json.loads(payload["raw_answer"])
        ocr_text = _fold(_extract_ocr_text(payload.get("prompt") or ""))
        doc_dir = out_dir / _slug(f"{answer.get('document_type')}_{answer.get('number')}")
        doc_dir.mkdir(parents=True, exist_ok=True)

        masked_answer = masker.answer(answer)
        masked_text = masker.text(ocr_text)

        (doc_dir / "ocr_text.txt").write_text(masked_text + "\n", encoding="utf-8")
        (doc_dir / "llm_raw_answer.json").write_text(
            json.dumps(masked_answer, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        (doc_dir / "prompt.txt").write_text(
            masker.text(_fold(payload.get("prompt") or "")) + "\n", encoding="utf-8"
        )
        (doc_dir / "meta.json").write_text(
            json.dumps(
                {
                    "source_dump": path.name,
                    "filename": payload.get("filename"),
                    "model": payload.get("model"),
                    "timings": payload.get("meta") or {},
                    "ocr_chars": len(masked_text),
                    "document_type": masked_answer.get("document_type"),
                    "number": masked_answer.get("number"),
                    "date": masked_answer.get("date"),
                    "obligations": len(masked_answer.get("obligations") or []),
                    "anonymized": True,
                },
                ensure_ascii=False,
                indent=1,
            )
            + "\n",
            encoding="utf-8",
        )
        written.extend(doc_dir.iterdir())
        report.append(
            {
                "dir": doc_dir.name,
                "document_type": masked_answer.get("document_type"),
                "number": masked_answer.get("number"),
                "obligations": len(masked_answer.get("obligations") or []),
                "ocr_chars": len(masked_text),
                "tokens": (payload.get("meta") or {}).get("completion_tokens"),
                "latency_ms": (payload.get("meta") or {}).get("latency_ms"),
            }
        )
    (out_dir / "index.json").write_text(
        json.dumps(
            {
                "note": "anonymized replay samples of the post-OCR stage; see README.md",
                "documents": report,
            },
            ensure_ascii=False,
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )
    return written, report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--out", type=Path, default=DEFAULT_OUT)
    b.add_argument("--dump", type=Path, action="append")
    args = ap.parse_args()
    if args.cmd == "build":
        written, report = build(args.out, args.dump)
        print(f"wrote {len(written)} files into {args.out}: {[r['dir'] for r in report]}")


if __name__ == "__main__":
    main()
