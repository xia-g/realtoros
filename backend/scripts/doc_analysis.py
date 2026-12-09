"""CLI for the document analysis stage.

    python -m backend.scripts.doc_analysis analyze файл.pdf --json out.json
    python -m backend.scripts.doc_analysis eval datasets/golden/doc_analysis/*.jsonl
    python -m backend.scripts.doc_analysis sft  datasets/golden/doc_analysis/*.jsonl \
        --out datasets/finetune/qwen_doc_analysis/train.jsonl
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from backend.ai.document_analysis import DocumentAnalyzer
from backend.ai.document_analysis.finetune import diff_fields, evaluate, load_golden, render_report, write_sft
from backend.ai.ocr import OCRService


async def _analyze_file(path: Path, use_llm: bool) -> dict:
    ocr = OCRService()
    ocr_result = await ocr.extract(path)
    analyzer = DocumentAnalyzer(enabled=use_llm)
    result = await analyzer.analyze(
        ocr_result.text,
        filename=path.name,
        page_count=ocr_result.page_count,
    )
    payload = result.to_json_dict()
    payload["_ocr"] = {"provider": ocr_result.provider, "confidence": ocr_result.confidence}
    return payload


async def _cmd_analyze(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if not path.exists():
        print(f"файл не найден: {path}", file=sys.stderr)
        return 2
    if args.text_file:
        text = Path(args.file).read_text(encoding="utf-8")
        result = await DocumentAnalyzer(enabled=not args.no_llm).analyze(
            text, filename=path.name
        )
        payload = result.to_json_dict()
    else:
        payload = await _analyze_file(path, use_llm=not args.no_llm)

    rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.json:
        Path(args.json).write_text(rendered, encoding="utf-8")
        print(f"записано: {args.json}")
    else:
        print(rendered)
    return 0


async def _cmd_eval(args: argparse.Namespace) -> int:
    pairs = []
    analyzer = DocumentAnalyzer(enabled=not args.no_llm)
    all_diffs = []
    for golden_path in args.golden:
        for record in load_golden(golden_path):
            actual = await analyzer.analyze(record["text"], filename=record.get("id", ""))
            pairs.append((actual, record["expected"]))
            for diff in diff_fields(actual, record["expected"]):
                all_diffs.append({"id": record.get("id", ""), **diff})
    report = evaluate(pairs)
    print(render_report(report))
    if all_diffs:
        print(f"\nрасхождений: {len(all_diffs)}")
        if args.show_diffs:
            for diff in all_diffs:
                print(json.dumps(diff, ensure_ascii=False))
    if args.json:
        Path(args.json).write_text(
            json.dumps({"report": report, "diffs": all_diffs}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return 0


def _cmd_sft(args: argparse.Namespace) -> int:
    records = []
    for golden_path in args.golden:
        records.extend(load_golden(golden_path))
    written = write_sft(records, args.out)
    print(f"записано {written} примеров в {args.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Document analysis (Tesseract → Qwen4 → JSON)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser("analyze", help="прогнать файл или текст через стадию анализа")
    p_analyze.add_argument("file")
    p_analyze.add_argument("--text-file", action="store_true", help="файл — это уже текст OCR")
    p_analyze.add_argument("--no-llm", action="store_true", help="только детерминированный слой")
    p_analyze.add_argument("--json", help="куда записать результат")
    p_analyze.set_defaults(func=_cmd_analyze, is_async=True)

    p_eval = sub.add_parser("eval", help="метрики на golden-наборе")
    p_eval.add_argument("golden", nargs="+")
    p_eval.add_argument("--no-llm", action="store_true")
    p_eval.add_argument("--json", help="куда записать отчёт")
    p_eval.add_argument("--show-diffs", action="store_true")
    p_eval.set_defaults(func=_cmd_eval, is_async=True)

    p_sft = sub.add_parser("sft", help="экспорт SFT-датасета для дообучения Qwen")
    p_sft.add_argument("golden", nargs="+")
    p_sft.add_argument("--out", required=True)
    p_sft.set_defaults(func=_cmd_sft, is_async=False)

    args = parser.parse_args(argv)
    if getattr(args, "is_async", False):
        return asyncio.run(args.func(args))
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
