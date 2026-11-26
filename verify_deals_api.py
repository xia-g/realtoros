"""Verify /api/v1/deals against live backend.main:app on localhost:8090."""
from __future__ import annotations

import json
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8090"


def post(path: str, payload: dict) -> dict:
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return {"status": e.code, "body": e.read().decode()[:500]}


def get(path: str, token: str | None = None) -> dict:
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(BASE + path, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return {"status": e.code, "body": e.read().decode()[:500]}


def main() -> None:
    login = post("/api/v1/auth/login", {"email": "test@example.com", "password": "password123"})
    print("LOGIN:", login)
    token = login.get("token") if isinstance(login, dict) else None

    deals = get("/api/v1/deals", token=token)
    print("DEALS:", deals)

    items = deals.get("items", []) if isinstance(deals, dict) else []
    print("ITEM COUNT:", len(items))
    for it in items[:5]:
        print("  -", it.get("id"), it.get("deal_number"), it.get("deal_stage"), it.get("transaction_price"))


if __name__ == "__main__":
    main()
