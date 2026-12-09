"""Fine-tuning support for the Qwen stage: dataset export and field-level eval.

Training happens on the GPU host; this module only prepares honest artefacts:

* :func:`to_sft_records` — reviewed ``{text, expected}`` pairs → chat JSONL
  (Qwen chat template, assistant turn = the exact analysis JSON);
* :func:`evaluate` / :func:`diff_fields` — measure a model against a golden set
  before and after training, so a fine-tune is accepted only on evidence.

Golden-set file format (``datasets/golden/doc_analysis/*.jsonl``), one object per
line::

    {"id": "dkp-2182", "text": "...OCR text...",
     "expected": {"document_type": "dkp", "number": "2182-НШИ", ...}}
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

from .normalize import refold_lines
from .prompt import SYSTEM_PROMPT, build_user_prompt
from .schema import AnalysisResult

#: Fields compared by :func:`evaluate` and rendered in the report.
_SCALARS = ("document_type", "number", "date")
_ENTITY_KEYS = {
    "persons": ("full_name", "inn", "passport_number"),
    "organizations": ("name", "inn", "ogrn"),
    "properties": ("cadastral_number", "address"),
    "amounts": ("kind", "amount"),
}


def _norm(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        value = round(value, 2)
    text = re.sub(r"\s+", " ", str(value)).strip().lower()
    return text.replace("ё", "е")


def load_golden(path: str | Path) -> list[dict]:
    records = []
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        record = json.loads(line)
        if "text" not in record or "expected" not in record:
            raise ValueError(f"{path}:{line_no}: 'text' and 'expected' are required")
        records.append(record)
    return records


def to_sft_records(records: Iterable[dict]) -> list[dict]:
    """Convert reviewed pairs into ``messages`` records for LoRA SFT."""
    out = []
    for record in records:
        text = refold_lines(record["text"])
        user = build_user_prompt(text, anchors={}, filename=record.get("filename", ""))
        assistant = json.dumps(record["expected"], ensure_ascii=False, sort_keys=True)
        out.append(
            {
                "id": record.get("id", ""),
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user},
                    {"role": "assistant", "content": assistant},
                ],
            }
        )
    return out


def write_sft(records: Iterable[dict], path: str | Path) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as fh:
        for record in to_sft_records(records):
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
    return count


def diff_fields(actual: AnalysisResult, expected: dict) -> list[dict]:
    """Field-level mismatches — the error analysis that drives the next iteration."""
    diffs: list[dict] = []
    actual_d = actual.to_json_dict()

    for key in _SCALARS:
        got, want = _norm(actual_d.get(key)), _norm(expected.get(key))
        if want and got != want:
            diffs.append({"field": key, "expected": want, "actual": got})

    for entity, fields in _ENTITY_KEYS.items():
        got_list = actual_d.get(entity) or []
        want_list = expected.get(entity) or []
        for field in fields:
            got_values = {_norm(item.get(field)) for item in got_list if _norm(item.get(field))}
            want_values = {_norm(item.get(field)) for item in want_list if _norm(item.get(field))}
            for missing in sorted(want_values - got_values):
                diffs.append({"field": f"{entity}[].{field}", "expected": missing, "actual": None})
            for extra in sorted(got_values - want_values):
                diffs.append({"field": f"{entity}[].{field}", "expected": None, "actual": extra})
    return diffs


def evaluate(pairs: Iterable[tuple[AnalysisResult, dict]]) -> dict:
    """Metrics over ``(actual, expected)`` pairs: scalar accuracy + entity F1."""
    counters: dict[str, dict[str, int]] = {}
    docs = 0

    def bump(key: str, kind: str) -> None:
        counters.setdefault(key, {"tp": 0, "fp": 0, "fn": 0})[kind] += 1

    for actual, expected in pairs:
        docs += 1
        diffs = diff_fields(actual, expected)
        actual_d = actual.to_json_dict()
        checked: set[str] = set()
        for key in _SCALARS:
            if not _norm(expected.get(key)):
                continue
            checked.add(key)
            bump(key, "tp" if _norm(actual_d.get(key)) == _norm(expected.get(key)) else "fp")
        for entity, fields in _ENTITY_KEYS.items():
            for field in fields:
                key = f"{entity}[].{field}"
                want = {_norm(i.get(field)) for i in expected.get(entity) or [] if _norm(i.get(field))}
                got = {_norm(i.get(field)) for i in actual_d.get(entity) or [] if _norm(i.get(field))}
                if not want and not got:
                    continue
                checked.add(key)
                for _ in want & got:
                    bump(key, "tp")
                for _ in want - got:
                    bump(key, "fn")
                for _ in got - want:
                    bump(key, "fp")
        # Unmatched diffs on fields that had no expectation at all still count.
        for diff in diffs:
            if diff["field"] in checked:
                continue
            bump(diff["field"], "fn" if diff["expected"] else "fp")

    metrics = {}
    for key, c in sorted(counters.items()):
        precision = c["tp"] / (c["tp"] + c["fp"]) if c["tp"] + c["fp"] else 0.0
        recall = c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        metrics[key] = {
            "precision": round(precision, 3),
            "recall": round(recall, 3),
            "f1": round(f1, 3),
            "support": c["tp"] + c["fn"],
        }

    scalar_keys = [k for k in _SCALARS if k in metrics]
    entity_keys = [k for k in metrics if k not in _SCALARS]
    doc_type_acc = metrics.get("document_type", {}).get("precision", 0.0)
    field_f1 = (
        sum(metrics[k]["f1"] for k in entity_keys) / len(entity_keys) if entity_keys else 0.0
    )
    return {
        "documents": docs,
        "document_type_accuracy": round(doc_type_acc, 3),
        "entity_field_f1": round(field_f1, 3),
        "scalar_fields": {k: metrics[k] for k in scalar_keys},
        "entity_fields": {k: metrics[k] for k in entity_keys},
    }


def render_report(result: dict) -> str:
    lines = [
        f"documents: {result['documents']}",
        f"document_type_accuracy: {result['document_type_accuracy']}",
        f"entity_field_f1: {result['entity_field_f1']}",
        "",
        "| field | precision | recall | f1 | support |",
        "| --- | --- | --- | --- | --- |",
    ]
    for section in ("scalar_fields", "entity_fields"):
        for key, m in result[section].items():
            lines.append(
                f"| {key} | {m['precision']} | {m['recall']} | {m['f1']} | {m['support']} |"
            )
    return "\n".join(lines)
