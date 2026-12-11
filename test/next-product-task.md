NEXT PRODUCT TASK

Task: Accept the OCR document-analysis stage on the dev host and close the Qwen4 fine-tuning loop
Source: docs/project_memory/PROJECT_STATE.json (canonical state, 2026-12-09); docs/ocr/DOCUMENT_ANALYSIS_PIPELINE.md
Current status: The stage is implemented and committed (`b1866ee`): upload → OCR (Tesseract / OCR Node) → Qwen4 structuring → `doc-analysis/1.0` JSON → routing by document type, with checksum-validated anchors, per-field confidence and anchors-only degradation. Unit checks on the coding host: 17 new tests, full unit 3175 passed / 11 skipped. Evidence `ev-ocr-doc-analysis-stage-20261209`. Not verified: a real Qwen4 call, the dev-DB write and any fine-tuning.
Dependencies:
  - Dev host with Tesseract + Qwen4 served over an OpenAI-compatible endpoint (port 8002 assumed); `.env` gets `AI_QWEN_ENDPOINT`, `AI_QWEN_MODEL=qwen4`, `DOC_ANALYSIS_MIN_CONFIDENCE=0.75`
  - Migration `110_document_intake_chain.sql` applied on the dev DB, then `init_runtime_privileges` re-run and `--verify-only` reporting `RESULT: OK`
  - Branch `opus/p0-6-green-suites` at `8683caf` pulled on the dev host; a fresh host builds its test DB with one command from `docs/architecture/target-database/RUNBOOK_FRESH_DB.md` (`python -m backend.scripts.bootstrap_test_db --admin-dsn ... --runtime-role ... --create-db --seed --stamp-alembic`)
  - GPU host for LoRA training (this workspace has no GPU)
Acceptance criteria:
  - `doc_analysis analyze <real document>` returns `analysis_mode: "llm"` with document type, parties, property, amounts and routing
  - Web upload: `GET /api/v1/upload/job/{id}` carries `analysis`, and `public.document_intake.metadata.analysis` holds the same JSON
  - Baseline `doc_analysis eval` recorded: `entity_field_f1` and `document_type_accuracy` on `datasets/golden/doc_analysis/`
  - 300+ reviewed `{text, expected}` pairs collected; `sft` export produced; LoRA trained on the GPU host
  - Post-training gate: `entity_field_f1` improved, `document_type_accuracy` not lower, zero checksum mismatches
Why this is next: the stage is code-complete but has never run against the real model; without the dev acceptance and a measured baseline the fine-tune has nothing to improve against.
Later gate (unchanged): production application of `109` plus the application release in its own approved window; step 10a `apply_sla_scan_schedule --apply` remains a separate ticket.
