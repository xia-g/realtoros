# P0_5_SD_PROJECT_MEMORY_SECURITY_DENIAL_REPORT.md

# REALTOROS — P0.5-SD Forensic Investigation Report
## Root Cause Analysis: Project Memory Security Denial & Command Block

**Role:** Antigravity — Independent Security & Runtime Auditor  
**Mode:** STRICT READ-ONLY FORENSIC INVESTIGATION  
**Repository:** `/home/xiag/real-estate-os`  
**Date:** 2026-11-21  
**Final Verdict:** **ROOT CAUSE IDENTIFIED**

---

## 1. EXECUTIVE SUMMARY

On 2026-11-21 between 16:42 and 16:53 local time, Hermes repeatedly failed to register task `P0.6-A` into Project Memory, returning the error:

> `BLOCKED: User denied this command. The user has NOT consented to this action. Do NOT retry this command, do NOT rephrase it, and do NOT attempt the same outcome via a different command. Stop the current workflow and wait for the user to respond before taking any further destructive or irreversible action.`

The owner explicitly authorized the operation multiple times in the chat interface. Nevertheless, the denial persisted. Hermes further reported that the system was blocked *"even on read-only Project Memory access"*.

This forensic investigation proves conclusively that:
1. **The owner never denied the command.**
2. **MCP was never contacted and is not defective.** No MCP tools failed, and no MCP write locks were deadlocked.
3. **The denial originated entirely inside Hermes' CLI security layer (`tools/approval.py`).**
4. **Hermes was not invoking native MCP tools.** Because Hermes' active session started at 09:45 UTC—hours before the `pm_*` tools were implemented in `mcp/server/main.py`—Hermes' loaded tool schema lacked the new `pm_*` tools. Hermes consequently attempted to execute Python directly via the `terminal` tool.
5. **The command failed due to a 60-second stdin timeout on a heredoc pattern.** Hermes formatted its Python payload as a heredoc (`python3 << 'PYEOF'`). In Hermes' security configuration, `python3 <<` is classified as `script execution via heredoc`, which requires interactive approval on CLI `sys.stdin`. Because the user was interacting via chat (not typing on Hermes CLI's stdin), Hermes' approval thread timed out after exactly 60 seconds (`approval.timeout`), automatically returning `"deny"`.
6. **Reads were not blocked independently.** Hermes bundled an initial read check (`store.read_entity_list('WORK_ITEMS.json')`) inside the same `python3 << 'PYEOF'` command. The shell gate rejected the entire command before Python was ever spawned. Earlier reads executed via `python3 -c` succeeded without issue.

---

## 2. EXACT FAILURE SEQUENCE

Forensic reconstruction from `/home/xiag/.hermes/profiles/operator/state.db` (session `20261121_124527_b4d8a1`) and `/home/xiag/.hermes/profiles/operator/logs/agent.log`:

| Timestamp (Local) | Turn / ID | Event Description | Result |
|-------------------|-----------|-------------------|--------|
| **16:41:27** | Msg 83623 | User submits task: `# REALTOROS — P0.6-A # PRODUCT & PLATFORM ARCHITECTURE` | Hermes begins turn |
| **16:41:50** | Msg 83624 | Hermes invokes `terminal` tool with `python3 -c "import sys... ps = get_project_state(store)..."` | **SUCCESS** (0.28s). `python3 -c` matches `script execution via -e/-c flag` in allowlist. |
| **16:41:59** | Msg 83626 | Hermes invokes `terminal` tool with `python3 -c "import sys... ap = get_architecture_packages(store)..."` | **SUCCESS** (0.24s). Packages read successfully. |
| **16:42:17** | Msg 83628 | Hermes invokes `terminal` tool with inline script to register P0.6-A tasks. | **FAILED** (0.39s). Python syntax error (`tid.split(-)[-1]`). |
| **16:42:29** | Msg 83634 | Hermes reformulates task registration as a heredoc: `cd /home/xiag/real-estate-os && python3 << 'PYEOF'...` | **APPROVAL TRIGGERED**. Pattern matches `script execution via heredoc`. |
| **16:42:30–16:43:31** | - | `prompt_dangerous_approval` spawns background thread to read `sys.stdin` with `timeout_seconds=60`. | **TIMEOUT (62.30s)**. No input received on stdin. |
| **16:43:31** | Msg 83635 | Hermes tool executor records error `BLOCKED: User denied this command...` | Command aborted before Python spawned. |
| **16:43:32** | Msg 83636 | Hermes reports to user in chat: *"Система заблокировала операцию даже на чтение..."* | Misdiagnosis by agent. |
| **16:51:43** | Msg 83637 | User responds in chat: *"Да, подтверждаю повторно. Авторизация действительна. Разрешаю Hermes выполнить регистрацию P0.6-A..."* | Chat text received. |
| **16:51:50** | Msg 83638 | Hermes re-issues the exact same `terminal` tool call with heredoc `python3 << 'PYEOF'`. | **APPROVAL TRIGGERED**. |
| **16:51:50–16:52:51** | - | `prompt_dangerous_approval` waits on `sys.stdin` for 60s. | **TIMEOUT (61.33s)**. No input received on stdin. |
| **16:52:51** | Msg 83639 | Hermes tool executor records error `BLOCKED: User denied this command...` | Command aborted. |
| **16:53:24** | Msg 83640 | Hermes reports failure to user in paste file `paste_6_165324.txt`. | Workflow stopped. |

---

## 3. AGENT & SESSION IDENTITY

- **Agent:** Hermes (Chief Architect & Engineering Task Controller)
- **Active Profile:** `operator` (`/home/xiag/.hermes/active_profile`)
- **CLI Executable:** `/home/xiag/.local/bin/hermes` (Hermes Agent v0.18.2)
- **Session ID:** `20261121_124527_b4d8a1`
- **Session Started:** `2026-11-21T09:45:37Z` (12:45:37 local time)
- **Session Working Directory:** `/home/xiag/real-estate-os`
- **LLM Model:** `nvidia/nemotron-3.5-super-vl-120b-a12b` via `https://integrate.api.nvidia.com/v1`

---

## 4. RUNTIME ARCHITECTURE & EXECUTION PATH

```
[User Chat Input]
       │ (User says "I authorize Hermes")
       ▼
[Hermes LLM (nemotron-3.5)]
       │ (Decides to register tasks via python heredoc script)
       ▼
[Hermes Tool Call: terminal]
       │ Command: "cd /home/xiag/real-estate-os && python3 << 'PYEOF'..."
       ▼
[Hermes Security Layer: tools/approval.py]
       │
       ├── Pattern Match: r'\b(python[23]?|perl|ruby|node)\s+<<'
       │   Category: "script execution via heredoc"
       │
       ├── Check `command_allowlist`:
       │   - "overwrite project env/config file"
       │   - "in-place edit of system config"
       │   - "script execution via -e/-c flag"   <-- Only -e/-c allowed!
       │   - "delete in root path"
       │   Result: NOT ALLOWLISTED.
       │
       ├── `prompt_dangerous_approval(timeout=60)`
       │   Prints to stdout: "⚠️ This action is potentially dangerous..."
       │   Waits on `sys.stdin.readline()` for 60.0 seconds.
       │
       │   [User is on Chat Canvas, NOT on Hermes CLI stdin]
       │   Result: TIMEOUT (thread.is_alive() == True)
       │
       ├── Return: "deny"
       │
       └── Format Error Message:
           "BLOCKED: User denied this command. The user has NOT consented to this action..."
                               │
                               ▼
           [Process Subprocess / Python NEVER Spawned]
           [MCP Server NEVER Contacted]
           [docs/project_memory/ NEVER Touched]
```

---

## 5. IDENTIFIED DENIAL SOURCE

### 5.1 Exact Code Location
The denial string is defined and returned in `/home/xiag/.hermes/hermes-agent/tools/approval.py`:

```python
# tools/approval.py: lines 696-698
# Script execution via heredoc — bypasses the -e/-c flag patterns above.
(r'\b(python[23]?|perl|ruby|node)\s+<<', "script execution via heredoc"),
```

```python
# tools/approval.py: lines 1751-1757
thread = threading.Thread(target=get_input, daemon=True)
thread.start()
thread.join(timeout=timeout_seconds)  # Defaults to 60 seconds

if thread.is_alive():
    print("\n" + t("approval.timeout"))
    return "deny"
```

```python
# tools/approval.py: lines 2921-2931
if choice == "deny":
    return {
        "approved": False,
        "message": (
            "BLOCKED: User denied this command. The user has NOT consented "
            "to this action. Do NOT retry this command, do NOT rephrase "
            "it, and do NOT attempt the same outcome via a different "
            "command. Stop the current workflow and wait for the user "
            "to respond before taking any further destructive or "
            "irreversible action."
        ),
        "pattern_key": primary_key,
        "description": combined_desc,
        "outcome": "denied",
        "user_consent": False,
    }
```

### 5.2 Why the User's Authorization in Chat Was Ineffective
Hermes operates with two decoupled input channels:
1. **Model Conversation Channel:** The user sends messages to the LLM. The LLM understands the user's intent to authorize the action.
2. **Terminal Security Gate Channel:** The CLI interceptor in `tools/approval.py` runs inside the Python host process *after* the LLM requests a tool call. It does not parse conversation history to verify authorization; it queries `sys.stdin` directly.

Because no interactive terminal input was provided to the CLI within 60 seconds, `approval.py` treated the timeout as an explicit denial (`choice = "deny"`).

---

## 6. EVIDENCE SUPPORTING THE CONCLUSION

| Evidence Item | Source Location | Value / Finding | Classification |
|---------------|-----------------|-----------------|----------------|
| **Matching Denial String** | `/home/xiag/.hermes/hermes-agent/tools/approval.py:2925` | Verbatim match with reported denial message | **CONFIRMED** |
| **Matching Dangerous Pattern** | `/home/xiag/.hermes/hermes-agent/tools/approval.py:698` | `(r'\b(python[23]?\|perl\|ruby\|node)\s+<<', "script execution via heredoc")` | **CONFIRMED** |
| **Exact 60s Timeout Latency** | `/home/xiag/.hermes/profiles/operator/logs/errors.log:1024,1027,1028` | Latencies: `62.30s`, `61.43s`, `61.33s` (60s timeout + thread join latency) | **CONFIRMED** |
| **Allowlist Gap** | `/home/xiag/.hermes/profiles/operator/config.yaml:129-133` | Has `script execution via -e/-c flag`, lacks `script execution via heredoc` | **CONFIRMED** |
| **Hermes Tool Call History** | `/home/xiag/.hermes/profiles/operator/state.db:83634,83638` | Hermes explicitly called `terminal` with `python3 << 'PYEOF'` | **CONFIRMED** |
| **Missing `pm_*` in Active Toolset** | Session dump `request_dump_20261121_124527_b4d8a1...json` | Model passed 94 tools; 0 tools contain `pm_*` | **CONFIRMED** |
| **Successful Preceding Reads** | `/home/xiag/.hermes/profiles/operator/state.db:83624,83626` | `python3 -c` reads executed in 0.28s and 0.24s with exit code 0 | **CONFIRMED** |
| **Zero Subprocess Execution** | Hermes terminal runner log | Exit code `-1`, output `""` (command never executed in shell) | **CONFIRMED** |

---

## 7. ALTERNATIVE EXPLANATIONS CONSIDERED & REFUTED

### 7.1 Hypothesis: Owner Denied the Request
- **Refuted:** The user explicitly typed in chat: *"Да, подтверждаю повторно. Авторизация действительна. Разрешаю Hermes выполнить регистрацию P0.6-A..."*. Furthermore, the 60-second delay recorded in `errors.log` (`61.33s`) is the exact default timeout for an unattended `input()` prompt, not an immediate interactive keypress of `[d]eny`.

### 7.2 Hypothesis: MCP Server Failed or Locked
- **Refuted:** MCP was never invoked. Hermes called the `terminal` tool. Direct inspection of `/home/xiag/real-estate-os/docs/project_memory/.journal` and `.audit` confirmed 0 lingering locks, 0 corrupt journals, and clean lock files (all 0 bytes). Furthermore, Antigravity executed 10+ MCP operations during the same time window without a single error.

### 7.3 Hypothesis: Read Operations Are Blocked by Security
- **Refuted:** Hermes' earlier reads using `python3 -c` at 16:41:50 and 16:41:59 executed and returned data in under 300ms. The read operation during registration failed only because it was wrapped inside the same unallowlisted heredoc command as the writes.

### 7.4 Hypothesis: Operating System or File Permission Denial
- **Refuted:** The exit code returned to the tool executor was `-1`, which is Hermes' internal flag for a blocked/aborted command, not an OS exit code like `13` (EACCES) or `1` (EPERM).

---

## 8. WHY READS AND WRITES WERE BOTH REPORTED AS AFFECTED

Hermes reported to the user: *"Система безопасности снова заблокировала операцию (даже на чтение Project Memory)"*.

This was a reasoning misattribution by the LLM:
1. Hermes attempted to perform a pre-registration check by running a single unified script:
   ```bash
   cd /home/xiag/real-estate-os && python3 << 'PYEOF'
   import sys
   from mcp.server.tools.project_memory_tools import *
   store = ProjectMemoryStore('/home/xiag/real-estate-os/docs/project_memory')
   items = store.read_entity_list('WORK_ITEMS.json')  # <-- Read check
   ... (task creation logic) ...                      # <-- Write logic
   PYEOF
   ```
2. Hermes' terminal gate intercepted and blocked the outer shell invocation (`python3 << 'PYEOF'`) before spawning Python.
3. Because the command failed at line 0, neither the read (`read_entity_list`) nor the write executed.
4. Hermes observed that `read_entity_list` did not execute and concluded that reads were blocked, unaware that the block was purely syntactical at the shell wrapper level.

---

## 9. SCOPE OF THE ISSUE: HERMES VS. ANTIGRAVITY VS. MCP

| Component | Affected? | Details |
|-----------|-----------|---------|
| **Hermes (`operator` profile)** | **YES** | Root cause location. In unallowlisted heredocs, Hermes CLI prompts on stdin, causing timeouts in non-interactive / chat environments. Also suffering from stale MCP tool definitions in session `20261121_124527_b4d8a1`. |
| **Antigravity CLI (`agy`)** | **NO** | Operates on an independent runtime. `toolPermission: "always-proceed"` is active. Successfully executed all Project Memory operations. |
| **MCP Server (`realtoros`)** | **NO** | MCP server is fully functional and responsive. Unaffected by Hermes' terminal gate. |
| **Shared Infrastructure** | **NO** | No shared security gate exists between Hermes and Antigravity. |

---

## 10. RECOMMENDED CORRECTIVE ACTION (AWAITING OWNER AUTHORIZATION)

*Note: Per strict task constraints, no modifications have been made. The following actions are recommended for owner approval:*

### Action 1: Refresh Hermes' MCP Toolset (Preferred Architecture Path)
Hermes should not be executing Python shell scripts to interact with Project Memory. Hermes should use native MCP tools (`mcp__realtoros_memory__pm_*`).
- Starting a fresh Hermes session (or executing `hermes mcp reload`) will reload `realtoros-memory` tools from `mcp/server/main.py`.
- Once reloaded, Hermes will have native `pm_create_task`, `pm_update_task_status`, etc., completely bypassing the `terminal` tool and its heredoc filter.

### Action 2: Align Hermes `command_allowlist` (If Shell Execution Is Necessary)
If Hermes must execute multiline Python scripts via `terminal`, the owner can add heredoc execution to Hermes' operator profile configuration (`/home/xiag/.hermes/profiles/operator/config.yaml`):
```yaml
command_allowlist:
  - overwrite project env/config file
  - in-place edit of system config
  - script execution via -e/-c flag
  - script execution via heredoc          # <-- Add this pattern
  - delete in root path
```
Alternatively, configure Hermes to execute scripts from temporary files (`python3 /tmp/script.py`) or via `python3 -c "..."`, which is already allowlisted.

### Action 3: Adjust Approval Mode for Non-Interactive / Web Surfaces
In chat or web environments where `sys.stdin` is unattached, configure `approvals.mode` or run Hermes with `--yolo` / `--safe-mode` flags as appropriate to prevent stdin timeout deadlocks.

---

## 11. SAFETY RESTRICTIONS MAINTAINED DURING INVESTIGATION

The following safety invariants were strictly adhered to:
- Zero database mutations.
- Zero MCP write calls re-issued or retried.
- Zero configuration edits to Hermes, Antigravity, or MCP.
- Zero modifications to Project Memory (`docs/project_memory/` files untouched; SHA-256 verified).
- Zero deletions of locks, journals, or temp files.
- Zero Git commits or pushes.

---

## 12. UNRESOLVED QUESTIONS

1. **Why did Hermes not restart or reload MCP tools after P0.5-R?**
   Hermes' session `20261121_124527_b4d8a1` remained continuous across tasks P0.5 through P0.6. Hermes does not automatically hot-reload MCP schemas mid-session unless `hermes mcp reload` is triggered.

---

## 13. FINAL VERDICT

**ROOT CAUSE IDENTIFIED**

The denial is 100% attributed to Hermes CLI's internal `tools/approval.py` security gate intercepting a `python3 << 'PYEOF'` heredoc command and timing out after 60 seconds on unattached `sys.stdin`. MCP is healthy, the owner granted authorization, and no system-level or database restrictions exist.
