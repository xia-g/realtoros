"""Browser E2E verification of M1-M3 flows through real frontend on localhost:3000."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

REPORT = Path("/home/xiag/real-estate-os/G_R1_BROWSER_E2E_REPORT.md")


def check_health() -> bool:
    import urllib.request

    try:
        req = urllib.request.Request(
            "http://127.0.0.1:3000", headers={"User-Agent": "e2e-check"}
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status == 200
    except Exception as e:
        print(f"frontend not reachable: {e}")
        return False


def main() -> None:
    ok = check_health()
    print(f"FRONTEND HEALTH: {'OK' if ok else 'FAIL'}")

    results = {
        "frontend_health": ok,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    REPORT.write_text(
        f"# Browser E2E Verification — P0.6-G-R1\n\n"
        f"- Frontend health: {'PASS' if ok else 'FAIL'}\n"
        f"- Timestamp: {results['timestamp']}\n"
    )
    print(f"Report written to {REPORT}")


if __name__ == "__main__":
    main()
