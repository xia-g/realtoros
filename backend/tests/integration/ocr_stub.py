"""OCRNode test adapter (STUB).

Implements only the two endpoints the application actually calls:

  POST /api/v1/jobs           -> {"job_id": "..."}
  GET  /jobs/{job_id}         -> OCRNode status document

This is a *test double for the external OCR provider*, not a production code
path: the application talks to it over real HTTP through its normal
`OCR_NODE_URL` setting. It never replaces verification of the real OCRNode
(PaddleOCR) — see the report for what remains unproven.

Responses are controlled by ``StubOCRServer.result`` so a test can switch
between a successful recognition and a provider failure.
"""

from __future__ import annotations

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class _Server(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying the current stub payload."""

    result: dict[str, Any]


class _Handler(BaseHTTPRequestHandler):
    server_version = "OCRNodeStub/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # silence test output
        return

    def _send(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        # The app submits to `{OCR_NODE_URL}/jobs`; OCRNode itself also serves
        # the versioned alias, so accept both.
        if self.path.rstrip("/") not in ("/jobs", "/api/v1/jobs"):
            self._send({"error": "not found"}, 404)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)  # the uploaded bytes are irrelevant to the stub
        job_id = str(uuid.uuid4())
        self.server.result["job_id"] = job_id
        # The submit path in the application accepts only 202.
        self._send({"job_id": job_id, "status": "pending"}, status=202)

    def do_GET(self) -> None:  # noqa: N802
        if not self.path.startswith("/jobs/"):
            self._send({"error": "not found"}, 404)
            return
        self._send(self.server.result["payload"])


class StubOCRServer:
    """Runs the stub on a free localhost port for the duration of a test."""

    def __init__(self) -> None:
        self._httpd = _Server(("127.0.0.1", 0), _Handler)
        self._httpd.result = {"job_id": None, "payload": {"status": "failed", "error": "stub not configured"}}
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    # ── lifecycle ────────────────────────────────────────────────────────
    def start(self) -> "StubOCRServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    @property
    def base_url(self) -> str:
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}"

    # ── payload builders ─────────────────────────────────────────────────
    def completed(
        self,
        *,
        document_type: str = "contract",
        confidence: float = 0.95,
        raw_text: str = "ДОГОВОР КУПЛИ-ПРОДАЖИ квартиры, г. Москва, ул. Тестовая, д. 1",
        entities: dict | None = None,
        profile: dict | None = None,
        include_profile: bool = True,
    ) -> None:
        self._httpd.result["payload"] = {
            "status": "completed",
            "normalized_document": {
                "document_type": document_type,
                "confidence": {"overall_confidence": confidence},
                "entities": entities
                or {
                    "company": ["ООО Ромашка"],
                    "persons": ["Иванов И.И."],
                    "vat_number": ["7701234567"],
                    "amount": ["1000000"],
                    "date": ["2026-01-01"],
                },
                "raw_text": raw_text,
                # OCRNode returns the structured profile; the app persists it.
                "profile": (profile if profile is not None else (None if not include_profile else {
                    "profile": {
                        "sections": {
                            "property": {
                                "address": "г. Москва, ул. Тестовая, д. 1, кв. 5",
                                "property_type": "apartment",
                            },
                            "identification": {"contract_number": "OCR-1"},
                            "financial_terms": {"total_price": "1000000"},
                        }
                    }
                })),
            },
        }

    def replay(self, captured: dict) -> None:
        """Serve a captured real-OCRNode response verbatim (regression fixture)."""
        self._httpd.result["payload"] = {
            "status": captured.get("status", "completed"),
            "normalized_document": captured["normalized_document"],
        }

    @classmethod
    def from_captured(cls, path) -> "StubOCRServer":
        """Serve the recorded output of a live OCRNode run (regression mode)."""
        server = cls()
        server.replay(json.loads(open(path, encoding="utf-8").read()))
        return server

    def failed(self, error: str = "OCR engine crashed") -> dict:
        payload = {"status": "failed", "error": error}
        self._httpd.result["payload"] = payload
        return payload
