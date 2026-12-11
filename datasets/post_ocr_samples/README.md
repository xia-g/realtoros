# Post-OCR replay samples

Recorded input and output of the document-analysis stage, so development can continue
on a host without OCR and without the Qwen4 llama.cpp server.

Each directory is one document, exactly as the stage saw it:

| file | what it is |
|---|---|
| `ocr_text.txt` | folded OCR text of the document (the stage input) |
| `prompt.txt` | the full user prompt that was sent to the model |
| `llm_raw_answer.json` | the model's JSON answer (parsed, as returned) |
| `meta.json` | model name, `completion_tokens`, `latency_ms`, `finish_reason`, counts |

`index.json` summarises all documents.

## Replay without OCR and without the model

```python
import json
from pathlib import Path
from backend.ai.document_analysis.analyzer import DocumentAnalyzer

class Replay:
    model_name = "qwen4-replay"
    last_raw_answer = ""
    last_raw_meta: dict = {}
    def __init__(self, answer): self._answer = answer
    async def chat_json(self, prompt, system, **kwargs): return self._answer

doc = Path("datasets/post_ocr_samples/dkp_2182_нши")
result = await DocumentAnalyzer(provider=Replay(json.load(open(doc / "llm_raw_answer.json")))).analyze(
    (doc / "ocr_text.txt").read_text(), filename="dkp.pdf"
)
```

`backend/tests/unit/ai/test_post_ocr_samples.py` does exactly this and asserts the shipped
behaviour (7 obligations, `review_state=auto`, confidence ≥ 0.9), so a regression in
normalisation, merging or routing shows up without any model running.

## Anonymisation

Personal data is not published. Names, INN, SNILS, passport data, birth dates,
registration addresses, phones and e-mails are replaced by synthetic values that keep the
format and valid checksums; one masker per build guarantees that the OCR text, the prompt
and the answer agree, so the deterministic anchors still resolve. Public bodies
(Комитет имущественных отношений, ГУ «Имущество Санкт-Петербурга») keep their names.

Rebuild the pack on the development host (dumps live in the git-ignored
`storage/doc_analysis_raw/`):

```bash
python -m backend.scripts.post_ocr_samples build --out datasets/post_ocr_samples
```
