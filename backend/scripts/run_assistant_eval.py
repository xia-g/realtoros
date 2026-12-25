"""Прогон golden-набора вопросов к внутреннему бухгалтерскому помощнику.

Создаёт изолированные данные организации в транзакции (в конце откат — следов
в БД не остаётся), задаёт в БД настройки ai.business.* для выбранного
OpenAI-совместимого endpoint (ключ берётся из переменной окружения и не
печатается), вызывает AssistantService.ask и считает:
  * retrieval — найдены ли ожидаемые источники / «не найдено»;
  * answer — есть ли ожидаемые факты в ответе;
  * llm_ok — доля успешных вызовов модели, средняя задержка.

Запуск:
  DATABASE_URL=... python -m backend.scripts.run_assistant_eval \
      --dsn postgresql+asyncpg://postgres@127.0.0.1:5432/reos_opr127 \
      --endpoint https://integrate.api.nvidia.com/v1 \
      --model qwen/qwen4-35b-a3b --key-env NVID
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

GOLDEN_PATH = Path(__file__).resolve().parents[1] / "tests" / "eval" / "assistant_golden.jsonl"


def _load_cases() -> list[dict]:
    cases = []
    with GOLDEN_PATH.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                cases.append(json.loads(line))
    return cases


async def _seed(conn, ids: dict) -> None:
    from sqlalchemy import text

    await conn.execute(
        text(
            "INSERT INTO public.users (user_id, email, first_name, last_name) "
            "VALUES (:id, :email, 'Eval', 'Bot')"
        ),
        {"id": ids["user_id"], "email": f"eval-{ids['user_id']}@example.test"},
    )
    await conn.execute(
        text(
            "INSERT INTO public.tenants (tenant_id, name, tenant_type) "
            "VALUES (:id, 'EvalOrg', 'AGENCY')"
        ),
        {"id": ids["tenant_id"]},
    )
    for key, value in (
        ("app.current_user_id", str(ids["user_id"])),
        ("app.current_tenant_id", str(ids["tenant_id"])),
        ("app.current_actor_type", "SERVICE"),
    ):
        await conn.execute(text("SELECT set_config(:k, :v, true)"), {"k": key, "v": value})
    await conn.execute(
        text(
            "INSERT INTO app.properties (property_id, tenant_id, property_type, status, "
            "address_raw, address_parsed, total_area, cadastral_number) VALUES "
            "(:id, :tenant_id, 'APARTMENT', 'ACTIVE', :address, '{}'::jsonb, 62.5, :cadastral)"
        ),
        {
            "id": ids["property_id"],
            "tenant_id": ids["tenant_id"],
            "address": ids["address"],
            "cadastral": ids["cadastral"],
        },
    )
    await conn.execute(
        text(
            "INSERT INTO app.clients (client_id, tenant_id, first_name, last_name, phone, "
            "client_type, qualification_status) VALUES "
            "(:id, :tenant_id, 'Алексей', 'Сидоров', '+79995556677', 'INDIVIDUAL', 'ACTIVE')"
        ),
        {"id": ids["client_id"], "tenant_id": ids["tenant_id"]},
    )
    await conn.execute(
        text(
            "INSERT INTO app.deals (deal_id, tenant_id, deal_number, property_id, lead_agent_id, "
            "transaction_price, commission_expected, commission_agreed) VALUES "
            "(:id, :tenant_id, '77-EVAL', :property_id, :user_id, 5000000, 150000, 120000)"
        ),
        {
            "id": ids["deal_id"],
            "tenant_id": ids["tenant_id"],
            "property_id": ids["property_id"],
            "user_id": ids["user_id"],
        },
    )
    await conn.execute(
        text(
            "INSERT INTO app.deal_parties (deal_id, tenant_id, role, client_id) "
            "VALUES (:deal_id, :tenant_id, 'BUYER', :client_id)"
        ),
        {"deal_id": ids["deal_id"], "tenant_id": ids["tenant_id"], "client_id": ids["client_id"]},
    )
    await conn.execute(
        text(
            "INSERT INTO app.deal_payments (payment_id, tenant_id, amount, paid_at, direction, "
            "method, payment_type, source_type, source_document_id, description, recording_state, created_by) "
            "VALUES (:id, :tenant_id, 120000, :paid_at, 'in', 'bank_transfer', 'commission_income', "
            "'bank_statement', 'doc-eval', 'Комиссия по сделке 77-EVAL', 'posted', :user_id)"
        ),
        {
            "id": ids["payment_id"],
            "tenant_id": ids["tenant_id"],
            "paid_at": date(2026, 12, 10),
            "user_id": ids["user_id"],
        },
    )
    await conn.execute(
        text(
            "INSERT INTO app.payment_allocations (allocation_id, payment_id, tenant_id, deal_id, "
            "allocation_type, amount) VALUES "
            "(:id, :payment_id, :tenant_id, :deal_id, 'commission_income', 120000)"
        ),
        {
            "id": ids["allocation_id"],
            "payment_id": ids["payment_id"],
            "tenant_id": ids["tenant_id"],
            "deal_id": ids["deal_id"],
        },
    )
    await conn.execute(
        text(
            "INSERT INTO app.payment_tax_assessments (assessment_id, payment_id, allocation_id, "
            "tenant_id, tax_treatment, tax_recognition_date, tax_basis, assessed_by) VALUES "
            "(:id, :payment_id, :allocation_id, :tenant_id, 'taxable_income', :paid_at, "
            "'Комиссионное вознаграждение', :user_id)"
        ),
        {
            "id": uuid4(),
            "payment_id": ids["payment_id"],
            "allocation_id": ids["allocation_id"],
            "tenant_id": ids["tenant_id"],
            "paid_at": date(2026, 12, 10),
            "user_id": ids["user_id"],
        },
    )
    await conn.execute(
        text(
            "INSERT INTO app.documents (document_id, tenant_id, deal_id, document_type, title, "
            "lifecycle_state, created_by) VALUES "
            "(:id, :tenant_id, :deal_id, 'DKP', 'Договор купли-продажи 77-EVAL', 'ACCEPTED', :user_id)"
        ),
        {
            "id": ids["document_id"],
            "tenant_id": ids["tenant_id"],
            "deal_id": ids["deal_id"],
            "user_id": ids["user_id"],
        },
    )
    from backend.application.operation_review import OperationReviewService

    review = await OperationReviewService(conn).record_operation(
        tenant_id=ids["tenant_id"],
        source_type="payment_order",
        source_document_id="po-eval",
        direction="out",
        amount=Decimal("15000"),
        counterparty="ООО «Банк»",
        payer="Сидоров Алексей Петрович",
        recipient="ООО «Банк»",
        purpose="Комиссия банка",
        actor_id=ids["user_id"],
    )
    assert review is not None


async def _configure_ai(engine, args) -> dict:
    from sqlalchemy import text

    api_key = os.environ.get(args.key_env, "") if args.key_env else ""
    if args.key_env and not api_key:
        raise SystemExit(f"env var {args.key_env} is empty")
    updates = {
        "ai.business.enabled": "true",
        "ai.business.provider": "qwen",
        "ai.business.endpoint": args.endpoint,
        "ai.business.model": args.model,
        "ai.business.api_key": api_key,
        "ai.business.max_tokens": str(args.max_tokens),
        "ai.business.timeout_s": str(args.timeout_s),
    }
    saved: dict[str, object] = {}
    async with engine.begin() as conn:
        for key, value in updates.items():
            old = (
                await conn.execute(
                    text("SELECT setting_value FROM public.system_settings WHERE setting_key = :k"),
                    {"k": key},
                )
            ).scalar_one_or_none()
            saved[key] = old
            await conn.execute(
                text(
                    "INSERT INTO public.system_settings (setting_key, setting_value) "
                    "VALUES (:k, to_jsonb(CAST(:v AS text))) "
                    "ON CONFLICT (setting_key) DO UPDATE SET setting_value = EXCLUDED.setting_value"
                ),
                {"k": key, "v": value},
            )
    from backend.ai.task_config import invalidate_task_ai_config

    invalidate_task_ai_config()
    return saved


async def _restore_ai(engine, saved: dict) -> None:
    from sqlalchemy import bindparam, text
    from sqlalchemy.dialects.postgresql import JSONB

    async with engine.begin() as conn:
        for key, old in saved.items():
            if old is None:
                await conn.execute(
                    text("DELETE FROM public.system_settings WHERE setting_key = :k"), {"k": key}
                )
            else:
                await conn.execute(
                    text(
                        "UPDATE public.system_settings SET setting_value = :v "
                        "WHERE setting_key = :k"
                    ).bindparams(bindparam("v", type_=JSONB)),
                    {"k": key, "v": old},
                )
    from backend.ai.task_config import invalidate_task_ai_config

    invalidate_task_ai_config()


def _norm(text: str) -> str:
    import re

    text = (text or "").lower().replace("\u00a0", " ")
    # Phone formatting from the model ("+7 999 555-66-77", "+7 (999) ...") must
    # still match the stored digits.
    return re.sub(r"(?<=\d)[\s\-()]+(?=\d)", "", text)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dsn", default=os.environ.get("ASSISTANT_EVAL_DATABASE_URL", ""))
    parser.add_argument("--endpoint", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--key-env", default="")
    parser.add_argument("--max-tokens", type=int, default=700)
    parser.add_argument("--timeout-s", type=int, default=60)
    parser.add_argument("--pause-s", type=float, default=2.0)
    parser.add_argument("--attempts", type=int, default=3)
    args = parser.parse_args()
    if not args.dsn:
        print("--dsn or ASSISTANT_EVAL_DATABASE_URL is required", file=sys.stderr)
        return 2
    if not args.endpoint or not args.model:
        print("--endpoint and --model are required for a real LLM run", file=sys.stderr)
        return 2
    os.environ["DATABASE_URL"] = args.dsn

    from sqlalchemy.ext.asyncio import create_async_engine

    from backend.application.assistant.service import AssistantService

    cases = _load_cases()
    ids = {name: uuid4() for name in (
        "tenant_id", "user_id", "property_id", "client_id", "deal_id",
        "payment_id", "allocation_id", "document_id",
    )}
    ids["address"] = "СПб, ул. Ясная, д. 12"
    ids["cadastral"] = f"78:34:0000000:{uuid4().hex[:4]}"

    engine = create_async_engine(args.dsn)
    saved = await _configure_ai(engine, args)
    results = []
    try:
        async with engine.connect() as conn:
            trans = await conn.begin()
            from sqlalchemy.ext.asyncio import AsyncSession

            session = AsyncSession(bind=conn, expire_on_commit=False)
            await _seed(conn, ids)
            service = AssistantService(
                session,
                tenant_id=ids["tenant_id"],
                organization_id=str(ids["tenant_id"]),
                user_id=ids["user_id"],
            )
            for case_index, case in enumerate(cases):
                if case_index and args.pause_s > 0:
                    await asyncio.sleep(args.pause_s)
                started = time.perf_counter()
                result = await service.ask(case["question"])
                attempt = 1
                while (
                    result["llm"]["status"] != "ok"
                    and attempt < args.attempts
                    and any(code in str(result["llm"].get("error") or "") for code in ("429", "500", "502", "503", "504", "timeout"))
                ):
                    await asyncio.sleep(args.pause_s * attempt * 2)
                    attempt += 1
                    result = await service.ask(case["question"])
                elapsed = int((time.perf_counter() - started) * 1000)
                answer = _norm(result["answer"])
                source_types = {s["type"] for s in result["sources"]}
                expect_sources = set(case.get("expect_sources") or [])
                not_found = bool(case.get("expect_not_found"))
                if not_found:
                    retrieval_ok = "не найдено" in answer or "не найдены" in answer
                    answer_ok = retrieval_ok
                else:
                    retrieval_ok = expect_sources.issubset(source_types)
                    keywords = case.get("expect_keywords") or []
                    answer_ok = bool(keywords) and all(_norm(k) in answer for k in keywords)
                    if not keywords:
                        answer_ok = retrieval_ok
                results.append(
                    {
                        "id": case["id"],
                        "retrieval_ok": retrieval_ok,
                        "answer_ok": answer_ok,
                        "llm_status": result["llm"]["status"],
                        "latency_ms": result["llm"].get("latency_ms") or elapsed,
                        "source_types": sorted(source_types),
                        "answer": result["answer"][:400],
                        "error": result["llm"].get("error"),
                    }
                )
            await trans.rollback()
            await session.close()
    finally:
        await _restore_ai(engine, saved)
        await engine.dispose()

    total = len(results)
    retrieval = sum(r["retrieval_ok"] for r in results) / total if total else 0.0
    answers = sum(r["answer_ok"] for r in results) / total if total else 0.0
    llm_ok = sum(r["llm_status"] == "ok" for r in results) / total if total else 0.0
    latencies = [r["latency_ms"] for r in results if r["latency_ms"]]
    summary = {
        "cases": total,
        "retrieval_accuracy": round(retrieval, 3),
        "answer_accuracy": round(answers, 3),
        "llm_success_rate": round(llm_ok, 3),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0,
        "results": results,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
