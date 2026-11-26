"""Verify /api/v1/deals against live backend.main:app on localhost:8090."""
from __future__ import annotations

import json
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8090"


def req(method: str, path: str, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body else None
    r = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        return e.code, json.loads(raw) if raw else {}


def main() -> None:
    # M3 Login
    s, b = req(
        "POST",
        "/api/v1/auth/login",
        {"email": "test@example.com", "password": "password123"},
    )
    print("LOGIN:", s, "token=", bool(b.get("token")), "user=", b.get("user", {}).get("full_name"), b.get("user", {}).get("role"))
    token = b.get("token")

    # Deals list
    s, b = req("GET", "/api/v1/deals", token=token)
    print("DEALS LIST:", s, "total=", b.get("total"), "items=", len(b.get("items", [])) if isinstance(b, dict) else "N/A")

    # Check if a deal exists to test detail
    items = b.get("items", []) if isinstance(b, dict) else []
    if items:
        did = items[0]["id"]
        s2, b2 = req("GET", f"/api/v1/deals/{did}", token=token)
        print("DEAL DETAIL:", s2, "deal_number=", b2.get("deal_number"), "deal_stage=", b2.get("deal_stage"))


if __name__ == "__main__":
    main()
