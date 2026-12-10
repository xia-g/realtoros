# Document analysis pipeline (OCR → Qwen → JSON → routing)

Статус: реализовано в коде, проверено на golden-наборе без модели; вызов реального
Qwen4 и приёмка на dev-сервере — отдельный шаг.

## Схема

```
web upload (/api/v1/upload/document)
   → OCR: OCR Node (если поднят) или локальный Tesseract
   → POST-OCR analysis (backend/ai/document_analysis)
        1. refold_lines      — склейка «одно слово на строку» из Tesseract
        2. extract_anchors   — детерминированные поля + проверка контрольных сумм
        3. Qwen4 (chat_json) — смысл: тип, роли, обязательства, адреса
        4. merge             — единое правило расхождений (см. ниже)
        5. routing           — что делать дальше по типу документа
   → accounting.document_intake (extracted_fields, profile)
   → public.document_intake.metadata.analysis  (JSON стадии)
   → ответ GET /api/v1/upload/job/{id}: ключ "analysis"
```

Пакет: `backend/ai/document_analysis/` (`schema.py`, `normalize.py`, `prompt.py`,
`analyzer.py`, `routing.py`, `finetune.py`), провайдер — `backend/ai/providers/qwen.py`.

## Настройки (.env)

```
AI_QWEN_ENDPOINT=http://127.0.0.1:8002/v1   # OpenAI-совместимый (llama.cpp/vLLM)
AI_QWEN_MODEL=qwen4
AI_QWEN_API_KEY=                            # локальному серверу обычно не нужен
AI_QWEN_TIMEOUT_S=120
DOC_ANALYSIS_ENABLED=true
DOC_ANALYSIS_TIMEOUT_S=90
DOC_ANALYSIS_MIN_CONFIDENCE=0.75            # ниже — результат уходит на ручную проверку
```

Если модель недоступна/таймаут, стадия **не ломает приём документа**: результат
строится по детерминированному слою (`analysis_mode="anchors_only"`), добавляется
warning `llm_unavailable`, маршрут принудительно `manual`.

## Что содержит JSON (`schema_version = doc-analysis/1.0`)

`document_type`/`document_family`, `number`, `date`, `place`, `persons[]`,
`organizations[]`, `properties[]`, `amounts[]`, `obligations[]`, `key_dates`,
`field_confidence` (путь поля → 0..1), `overall_confidence`, `warnings`,
`needs_review`, `routing{intent, review_state, steps[]}`.

Правила доверия:

* ИНН/ОГРН/СНИЛС/кадастровый номер принимаются только при верной контрольной сумме;
  невалидное значение вычищается и попадает в `warnings`.
* При расхождении модели и детерминированного слоя действует одно правило
  (`CONFIDENT_MODEL_WINS = 0.75` в `analyzer.py`): если модель сама указала
  уверенность поля ≥ 0.75 — берётся значение модели, иначе остаётся значение
  регулярки. Исключение — идентификаторы с контрольной суммой: там всегда
  побеждает валидный якорь. Любое расхождение пишется как `*_disagreement`
  и снижает confidence поля.
* У сущностей есть `evidence` — цитата из текста; без цитаты confidence ниже.

## Маршрутизация

| тип | intent | review |
| --- | --- | --- |
| dkp | create_deal | auto |
| lease | create_lease | auto |
| egrn | update_property | auto |
| act | confirm_transfer | auto |
| invoice / bank_document | book_invoice / book_payment | auto |
| passport | identity_check | manual |
| power_of_attorney | verify_authority | manual |
| receipt / tax_document | record_payment / book_tax | manual |
| unknown | manual_review | blocked |

Шаги (`routing.steps[]`) — конкретные действия: `match_deal`, `update_property`,
`update_client`, `create_accounting_posting` и т.д.; потребитель маршрута —
следующий этап разработки, в этой стадии он только вычисляется и сохраняется.

## Команды

```bash
# прогнать файл (Tesseract локально) или готовый текст
.venv/bin/python -m backend.scripts.doc_analysis analyze doc.pdf --json out.json
.venv/bin/python -m backend.scripts.doc_analysis analyze text.txt --text-file --no-llm

# метрики на golden-наборе (реальный Qwen; --no-llm — только детерминированный слой)
.venv/bin/python -m backend.scripts.doc_analysis eval datasets/golden/doc_analysis/*.jsonl \
    --show-diffs --json /tmp/eval.json

# экспорт SFT-датасета для дообучения
.venv/bin/python -m backend.scripts.doc_analysis sft datasets/golden/doc_analysis/*.jsonl \
    --out datasets/finetune/qwen_doc_analysis/train.jsonl
```

Golden-набор: `datasets/golden/doc_analysis/*.jsonl`, по одному объекту на строку:
`{"id", "text", "expected": {...}}`. Сейчас один реальный ДКП 2182-НШИ (полные
реквизиты, суммы, стороны). Для дообучения нужно 300–1000 размеченных документов;
expected правится человеком, `text` берётся из фактического OCR.

## Дообучение (на GPU-хосте, не на этой машине)

1. Собрать 300+ пар `{text, expected}` (золотой набор + подтверждённые оператором
   результаты из `public.document_intake.metadata.analysis`).
2. `sft` → `train.jsonl` (формат chat, system = промпт стадии).
3. LoRA (пример для Qwen, transformers+peft):

```bash
python -m trl.train_sft --model_name_or_path Qwen/Qwen-<size> \
  --dataset_name datasets/finetune/qwen_doc_analysis/train.jsonl \
  --dataset_text_field messages --max_length 8192 --packing False \
  --per_device_train_batch_size 1 --gradient_accumulation_steps 8 \
  --lora_r 16 --lora_alpha 32 --learning_rate 1e-4 --num_train_epochs 3 \
  --output_dir /models/qwen-doc-analysis
```

4. Слить LoRA и поднять OpenAI-совместимый сервер (`llama.cpp --jinja` или vLLM),
   прописать `AI_QWEN_ENDPOINT`/`AI_QWEN_MODEL`.
5. Приёмка: `eval` до и после. Гейт — `entity_field_f1` вырос, `document_type_accuracy`
   не упал, расхождений по контрольным суммам нет. Иначе fine-tune не принимается.

## Ограничения текущей проверки

* Реальный вызов Qwen4 проверен на dev-хосте (llama.cpp, порт 8088): ДКП 2182-НШИ —
  `analysis_mode=llm`, 356 с, confidence 0.915, `routing.review_state=auto`; акт ПП —
  244 с, 0.797, тоже `auto`. На этом хосте модель CPU-only (~5 ток/с), поэтому
  профиль задачи `doc_analysis` держит `max_tokens=8192` и `timeout=600`.
* `GET /api/v1/upload/job/{id}` при готовом OCR выполняет всю обработку документа,
  включая стадию анализа. Поэтому повторный опрос переиспользует уже сохранённый
  `public.document_intake.metadata.analysis` (если `analysis_mode=llm`), а не гоняет
  модель заново — первый вызов после загрузки остаётся дорогим, последующие дешёвые.
* Маршрут вычисляется и сохраняется, но исполнение шагов (создание сделки и т.п.)
  остаётся за следующим этапом.
