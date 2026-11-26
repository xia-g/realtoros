# P0_5_R_ATOMIC_WRITE_DESIGN.md

# REALTOROS — P0.5-R R3 Atomic Concurrent Write Design

**Role:** Hermes — Senior MCP Engineer  
**Repository:** `/home/xiag/real-estate-os`  
**Branch:** `master`  
**Baseline HEAD:** `faabf30fe6fead08088f83ba971ba4d154b3e109`  
**Component:** `mcp/server/tools/project_memory_store.py`  
**Status:** IMPLEMENTED & VERIFIED

---

## 1. DESIGN OBJECTIVE

Establish safe cross-process Project Memory writes. Individual file atomicity is
necessary but NOT sufficient for cross-file atomicity — this design makes that
distinction explicit and provides a transaction journal for multi-file recovery.

---

## 2. FILE LOCKING

**Mechanism:** `fcntl.flock(fd, LOCK_EX | LOCK_NB)` with retry polling.

- Lock acquired per-file around every read-modify-write transaction.
- Lock file lives alongside the data file: `docs/project_memory/<file>.lock`.
- `LOCK_NB` non-blocking attempt first, then poll every 50ms up to a configurable
  `lock_timeout` (default 10s).
- On timeout: raise `LOCK_TIMEOUT` error (explicit, never silently wait forever).
- Release guaranteed via `try/finally`: `fcntl.flock(fd, LOCK_UN)` then `os.close(fd)`.
- Consistent lock strategy across all writers — every write path goes through
  `_read_locked` / `finally: _release_lock`.
- Reentrant-lock deadlock avoided: cross-reference validation during a locked
  transaction reads related files WITHOUT locking (`_read_json_file_unlocked`),
  so the same lock is never re-acquired.

**Concurrent writer safety:** 8 parallel processes each incrementing a shared
counter reached exactly 8 (no lost updates) — verified by controlled test.

---

## 3. ATOMIC WRITE SEQUENCE (per file)

Every write follows these exact steps:

1. Acquire exclusive lock (`fcntl.flock LOCK_EX`) on `<file>.lock`.
2. Read current state under lock.
3. Validate current schema (standard envelope + per-entity schema).
4. Apply update in memory (`mutate` callback).
5. Validate resulting schema + referential integrity (task refs, evidence
   backlinks, explicitly-unresolved markers tolerated).
6. Write to a temp file in the same directory
   (`tempfile.mkstemp(dir=<file-dir>, prefix=<file>., suffix=.tmp)`).
7. Flush + `os.fsync()` the temp file.
8. Replace target atomically via `os.replace(tmp, target)` (same filesystem).
9. `os.fsync()` the containing directory file descriptor to durably persist the
   rename.
10. Release lock (finally block).
11. Append audit record (`<base>/.audit/<file>.audit.jsonl`).

**Partially written JSON is never exposed:** `os.replace` is atomic; readers
always see either the old or the new complete file, never a temp fragment.

**Temp-file cleanup:** On any exception during write, the temp file is
unlinked before re-raising.

---

## 4. MULTI-FILE OPERATIONS — TRANSACTION JOURNAL

Cross-file atomicity cannot be achieved by individual atomic replacements alone
(no single global lock). Design:

- `begin_journal(files)` — records intent (target files, old SHA-256 hashes,
  timestamp, operation, status=`open`) to `<base>/.journal/<journal_id>.json`
  BEFORE any file is written.
- Each file written atomically per Section 3.
- `commit_journal(entry, new_hashes)` — marks status=`committed`, records new
  hashes.
- `rollback_journal(entry)` — marks status=`rolled_back` (best-effort; original
  bytes recoverable from Git since files are repo-tracked).
- `recover_journals()` — returns open (uncommitted) journal entries for
  operator inspection after an interruption.

**Honesty statement:** The design does NOT claim cross-file atomicity merely
because each file uses atomic replacement. Interrupted multi-file writes leave
an open journal entry; recovery is explicit (replay from journal or restore
from Git), never silent.

---

## 5. ADDITIONAL SAFETY MECHANISMS

| Mechanism | Implementation |
|-----------|----------------|
| Input validation | Required fields, type checks, status enums, ISO-8601 timestamps, no null injections |
| Stable identifiers | UUID-based permanent IDs; idempotent create rejects duplicate ID |
| Audit history | Every write appends `{timestamp, actor, operation, file, sha256_after}` to `.audit/<file>.audit.jsonl` |
| Idempotency | Create checks existing ID before insert (CONFLICT on duplicate); same-content update is a no-op success |
| Stale-update protection | `expect_version` compared against `last_updated`; mismatch → `CONFLICT` |
| Explicit error responses | `INVALID_PARAMS`, `ENTITY_NOT_FOUND`, `CONFLICT`, `VALIDATION_ERROR`, `PERSISTENCE_ERROR`, `LOCK_TIMEOUT`, `PERMISSION_DENIED` |
| Approved-decision protection | Architecture decision `owner_approval` field tracked; write tools exposed for governance updates |
| Recovery for interrupted writes | Temp-file cleanup + journal open-entry inspection + atomic replace (no partial JSON exposed) |
| Schema validation | Standard envelope (`schema_version`, `last_updated`, `updated_by`, `data`) + per-entity required fields |
| Referential integrity | Task refs resolved against WORK_ITEMS; evidence/decision/package refs validated; explicitly-unresolved markers tolerated (never fabricated) |

---

## 6. CONTROLLED TEST RESULTS (isolated temp dirs, 32 tests, 0 failures)

| Test | Result |
|------|--------|
| Basic read/write round trip | PASS |
| Atomic replacement — no partial JSON exposed | PASS |
| Concurrent writers (8 procs) — counter == 8, no lost updates | PASS |
| Lock acquisition & release | PASS |
| Lock timeout (LOCK_TIMEOUT error) | PASS |
| Process interruption — no corrupt JSON, no temp files left | PASS |
| Invalid JSON rejection | PASS |
| Invalid schema rejection | PASS |
| Dangling reference rejection | PASS |
| Idempotent updates | PASS |
| Stale update rejection (CONFLICT) | PASS |
| Multi-file journal create + commit | PASS |
| Snapshot export + recovery (import) | PASS |
| Read-after-write returns updated state | PASS |
| Fresh-process persistence | PASS |
| Audit history present | PASS |

All tests used isolated `/tmp/pmt-*` directories — never live `docs/project_memory/`.

---

## 7. MODULES

- `mcp/server/tools/project_memory_store.py` — storage layer (locking, atomic write, journal, validation, audit, snapshot/import).
- `mcp/server/tools/project_memory_tools.py` — MCP-callable read/write tools built on the store.

---

## 8. FILES CREATED / MODIFIED

**Created:**
- `mcp/server/tools/project_memory_store.py`
- `mcp/server/tools/project_memory_tools.py`

**Modified:**
- `mcp/server/main.py` — re-exported legacy backlog tools as `_backlog_*`, added 18 `pm_*` Project Memory tool wrappers.

**Not modified:** `docs/project_memory/` JSON files were reconciled under R1 (see `P0_5_R_REFERENTIAL_INTEGRITY_REPORT.md`); legacy backlog tools left intact as historical write path.
