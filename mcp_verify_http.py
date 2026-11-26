"""Raw HTTP MCP client verification for realtoros-memory Streamable HTTP server."""
from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:9090/mcp"


def parse_sse_json(resp):
    """Parse an SSE-formatted MCP response body into a JSON object."""
    text = resp.text
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            data = line[len("data:"):].strip()
            try:
                return json.loads(data)
            except json.JSONDecodeError:
                return None
    # Fallback: try plain JSON
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def mcp_request(method, params=None, request_id=None, session_id=None):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    payload = {"jsonrpc": "2.0", "id": request_id if request_id is not None else str(uuid.uuid4()), "method": method}
    if params is not None:
        payload["params"] = params
    return httpx.post(BASE, headers=headers, json=payload, timeout=30.0)


def extract_text(content):
    parts = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and "text" in block:
                parts.append(block["text"])
    elif isinstance(content, dict) and "text" in content:
        parts.append(content["text"])
    return "\n".join(parts)


def main():
    errors = []
    session_id = None

    # 1. MCP initialize
    print("=== MCP Initialize ===")
    resp = mcp_request("initialize", {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "verify-client", "version": "1.0.0"},
    }, request_id=1)
    print("  HTTP status:", resp.status_code)
    print("  Mcp-Session-Id:", resp.headers.get("Mcp-Session-Id"))
    session_id = resp.headers.get("Mcp-Session-Id")
    if session_id:
        print("  Session ID:", session_id)
    try:
        body = parse_sse_json(resp)
        result = body.get("result", {})
        print("  protocolVersion:", result.get("protocolVersion"))
        print("  capabilities:", result.get("capabilities"))
        print("  serverInfo:", result.get("serverInfo"))
    except Exception as exc:
        errors.append("initialize response parse: %s" % exc)
        print("  RAW:", resp.text[:500])

    if resp.status_code != 200:
        errors.append("initialize HTTP %s" % resp.status_code)
        print("\n=== RESULT ===")
        for e in errors:
            print("  -", e)
        return 1

    # 2. tools/list
    print("\n=== tools/list ===")
    resp = mcp_request("tools/list", {}, request_id=2, session_id=session_id)
    print("  HTTP status:", resp.status_code)
    try:
        body = parse_sse_json(resp)
        tools = body.get("result", {}).get("tools", [])
        print("  tool count:", len(tools))
        for t in sorted(tools, key=lambda x: x.get("name", "")):
            print("  -", t.get("name"))
        expected_count = 47
        if len(tools) != expected_count:
            errors.append("tool count mismatch: expected %d, got %d" % (expected_count, len(tools)))
    except Exception as exc:
        errors.append("tools/list parse: %s" % exc)
        print("  RAW:", resp.text[:500])

    # 3. Read-only tool calls
    read_only_tools = [
        "pm_get_project_state",
        "pm_get_current_phase",
        "pm_get_blockers",
        "pm_get_next_task",
    ]

    pm_dir = Path("/home/xiag/real-estate-os/docs/project_memory")
    canonical_files = {
        "pm_get_project_state": "PROJECT_STATE.json",
        "pm_get_current_phase": "PROJECT_STATE.json",
        "pm_get_blockers": "BLOCKERS.json",
        "pm_get_next_task": "WORK_ITEMS.json",
    }

    print("\n=== Read-only tool calls ===")
    for tool_name in read_only_tools:
        try:
            resp = mcp_request("tools/call", {"name": tool_name, "arguments": {}}, request_id=3, session_id=session_id)
            print("\n  %s: HTTP %s" % (tool_name, resp.status_code))
            try:
                body = parse_sse_json(resp)
                result = body.get("result", {}) if body else {}
                content = result.get("content", [])
                text = extract_text(content)
                try:
                    parsed = json.loads(text)
                    print("    type: json, keys:", list(parsed.keys())[:8])
                except (json.JSONDecodeError, TypeError):
                    parsed = None
                    print("    preview:", text[:200])

                canonical_file = canonical_files.get(tool_name)
                if canonical_file and parsed is not None:
                    cf_path = pm_dir / canonical_file
                    if cf_path.exists():
                        canonical_text = cf_path.read_text()
                        try:
                            canonical_parsed = json.loads(canonical_text)
                            data_section = parsed.get("data", {}) if isinstance(parsed, dict) else {}
                            canonical_data = canonical_parsed.get("data", {}) if isinstance(canonical_parsed, dict) else {}
                            if isinstance(data_section, dict) and isinstance(canonical_data, dict):
                                # Tools return specific views (subsets), so check canonical keys are present
                                canonical_keys = set(canonical_data.keys())
                                returned_keys = set(data_section.keys())
                                coverage = canonical_keys & returned_keys
                                match = canonical_keys.issubset(returned_keys)
                                print("    vs %s: keys_match=%s (returned %d/%d canonical keys)" % (canonical_file, match, len(coverage), len(canonical_keys)))
                                if not match:
                                    errors.append("%s: data keys incomplete vs %s" % (tool_name, canonical_file))
                            else:
                                print("    vs %s: structure differs" % canonical_file)
                        except json.JSONDecodeError:
                            print("    vs %s: canonical file is not JSON" % canonical_file)
                    else:
                        print("    vs %s: file not found" % canonical_file)
            except Exception as exc:
                errors.append("%s: %s" % (tool_name, exc))
                print("    RAW:", resp.text[:500])
        except Exception as exc:
            errors.append("%s (outer): %s" % (tool_name, exc))

    print("\n=== RESULT ===")
    if errors:
        print("CONDITIONAL PASS - errors:")
        for e in errors:
            print("  -", e)
        return 1
    print("PASS - all MCP checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
