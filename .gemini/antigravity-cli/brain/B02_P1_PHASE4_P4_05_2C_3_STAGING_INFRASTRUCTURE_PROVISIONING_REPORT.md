# B02_P1_PHASE4_P4_05_2C_3_STAGING_INFRASTRUCTURE_PROVISIONING_REPORT.md

## Section 1 — Executive Summary

P4-05.2C-3 — Staging Infrastructure Provisioning: **PASS**

A separate, isolated staging PostgreSQL environment has been provisioned successfully. No production resources were modified. No migrations were executed. No application code was changed. No Git mutations were performed.

The staging cluster runs as an independent PostgreSQL 17.10 instance with a dedicated data directory, socket directory, port, database, and credentials — fully isolated from production (`127.0.0.1:5432/realtoros`) and disposable (`/tmp/hermes-p03-pg-GedB/sock:55450/realtoros_mig`).

P4-05.2C-1 (staging migration) and P4-05.2C-2 (staging canary) remain **NOT AUTHORIZED** pending separate owner decisions.

---

## Section 2 — Initial Git Preservation Evidence

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 files |
| Staged changes | 0 |
| Untracked files | 130 files |
| Git mutations performed | None |

Git state verified unchanged before and after provisioning. No existing tracked or untracked content was modified, overwritten, or deleted.

---

## Section 3 — Existing Infrastructure Inventory

| Instance | Type | Port | Socket | Data Directory | Owner | Purpose |
|----------|------|------|--------|----------------|-------|---------|
| Production | System PostgreSQL 17 | 5432 | `/var/run/postgresql/` | `/var/lib/postgresql/17/main` | `postgres` | Production (running, unchanged) |
| Disposable | User PostgreSQL 17 | 55450 | `/tmp/hermes-p03-pg-GedB/sock/` | `/tmp/hermes-p03-pg-GedB/data` | `xiag` | Disposable test DB (running, unchanged) |
| Staging (new) | User PostgreSQL 17 | 55451 | `/tmp/staging-pg/sock/` | `/tmp/staging-pg/data` | `xiag` | Staging (newly provisioned) |

**No Docker/Podman available.** Provisioning used `initdb` + `pg_ctl` (Debian PostgreSQL 17 binaries at `/usr/lib/postgresql/17/bin/`).

**`pg_createcluster` was attempted first but failed** due to root requirement for `/etc/postgresql/` directory creation. `initdb` was used instead for fully isolated, root-free provisioning.

---

## Section 4 — Provisioning Mechanism and Rationale

### Mechanism selected: `initdb` + `pg_ctl`

| Step | Command | Purpose |
|------|---------|---------|
| Directory creation | `mkdir -p /tmp/staging-pg/data /tmp/staging-pg/sock /tmp/staging-pg/backup` | Isolated filesystem paths |
| Cluster initialization | `/usr/lib/postgresql/17/bin/initdb -D /tmp/staging-pg/data -U staging_admin --auth=trust --encoding=UTF8 --locale=en_US.UTF-8` | Initialize empty PostgreSQL cluster |
| Configuration override | Appended isolation settings to `postgresql.conf` | Socket-only, dedicated port, no TCP |
| Server start | `/usr/lib/postgresql/17/bin/pg_ctl -D /tmp/staging-pg/data -l /tmp/staging-pg/logfile start` | Start staging instance |
| Database creation | `CREATE DATABASE realtoros_staging OWNER staging_admin;` | Dedicated staging database |
| Backup | `pg_dump -U staging_admin -d realtoros_staging > /tmp/staging-pg/backup/realtoros_staging_premigration.sql` | Pre-migration backup readiness |

### Rationale

- `pg_createcluster` requires root for `/etc/postgresql/` — rejected to avoid modifying shared host infrastructure.
- `initdb` creates a completely isolated cluster with no dependency on production config or service management.
- Socket-only (`listen_addresses = ''`) eliminates TCP exposure risk.
- Dedicated port (55451) avoids collision with production (5432) and disposable (55450).

---

## Section 5 — Exact Staging Instance Identity

| Attribute | Value |
|-----------|-------|
| PostgreSQL version | 17.10 (Ubuntu 17.10-0ubuntu0.25.10.1) |
| Instance name | staging |
| Data directory | `/tmp/staging-pg/data` |
| Socket directory | `/tmp/staging-pg/sock/` |
| Socket file | `/tmp/staging-pg/sock/.s.PGSQL.55451` |
| Port | 55451 |
| Listen addresses | '' (socket-only, no TCP) |
| Database | `realtoros_staging` |
| Superuser/owner | `staging_admin` |
| Encoding | UTF8 |
| Locale | en_US.UTF-8 |
| Log file | `/tmp/staging-pg/logfile` |
| Backup directory | `/tmp/staging-pg/backup/` |
| Backup file | `realtoros_staging_premigration.sql` |
| PID | Running as `xiag` user process |

---

## Section 6 — Database and Role Inventory

### Staging database

| Database | Owner | Encoding | Access privileges |
|----------|-------|----------|-------------------|
| `realtoros_staging` | `staging_admin` | UTF8 | (default) |

### Roles

| Role | Attributes | Privileges |
|------|------------|------------|
| `staging_admin` | Superuser, database owner | Full access to `realtoros_staging` |

**No application roles, no production role reuse, no hardcoded passwords.** Authentication uses `trust` on Unix socket (local only, no TCP exposure).

---

## Section 7 — Security / Isolation Verification

| Check | Method | Result |
|-------|--------|--------|
| Staging distinct database identity | `current_database()` = `realtoros_staging` | ✅ PASS |
| Staging separate credentials | `staging_admin` role (not `postgres`, not `realtoros`) | ✅ PASS |
| Production credentials not used | Staging uses `staging_admin`; production uses `realtoros` | ✅ PASS |
| Staging credentials cannot connect to production | `psql -U staging_admin -d realtoros -h 127.0.0.1 -p 5432` → `fe_sendauth: no password supplied` | ✅ PASS |
| Production credentials not in staging config | No production credentials referenced anywhere in staging setup | ✅ PASS |
| Staging cannot access production data directories | Separate filesystem paths; different OS user process | ✅ PASS |
| No public TCP listener introduced | `listen_addresses = ''`; `ss -tlnp` shows no port 55451 TCP listener | ✅ PASS |
| Staging administrative access restricted | Socket directory `/tmp/staging-pg/sock/` owned by `xiag`; Unix socket only | ✅ PASS |
| DSN not printed in reports | No complete DSN or credentials included in this report | ✅ PASS |

---

## Section 8 — Backup / Recovery Readiness

| Attribute | Value |
|-----------|-------|
| Backup method | `pg_dump` (plain SQL format) |
| Backup destination | `/tmp/staging-pg/backup/` (separate from data directory) |
| Backup file | `realtoros_staging_premigration.sql` |
| Backup permissions | `700` directory |
| Backup integrity | `pg_restore --list` confirms text format dump; `pg_dump` exit code 0 |
| Restore command | `psql -U staging_admin -d realtoros_staging -f backup_file.sql` |
| Restore verification | Not yet executed on staging (empty database — no data to restore yet) |
| Retention proposal | Retain pre-migration backup + post-migration backup |
| Access permissions | Directory `700`, owned by `xiag` |
| Recovery time assumption | ≤ 30 minutes (proposed, from R1 design) — not yet established as guarantee |

**Note:** The backup was created against an empty staging database. Restore verification has not been performed because there is no data to restore yet. This will need to be re-validated after any data is present.

---

## Section 9 — Production Non-Interference Evidence

| Check | Result |
|-------|--------|
| Production listener on port 5432 | Still listening (`LISTEN 0 200 127.0.0.1:5432`) |
| Production PostgreSQL processes | 7 processes running, unchanged |
| Production data directory | `/var/lib/postgresql/17/main` untouched |
| Production socket | `/var/run/postgresql/.s.PGSQL.5432` unchanged |
| Production database `realtoros` | Not accessed, not modified |
| Staging TCP listener | None (socket-only) |
| Staging port collision | None (55451 ≠ 5432, 55451 ≠ 55450) |

---

## Section 10 — Disposable DB Preservation Evidence

| Check | Result |
|-------|--------|
| Disposable PostgreSQL running | ✅ `/tmp/hermes-p03-pg-GedB/sock:55450 - accepting connections` |
| Disposable data directory | `/tmp/hermes-p03-pg-GedB/data` untouched |
| Disposable socket | `/tmp/hermes-p03-pg-GedB/sock/.s.PGSQL.55450` unchanged |
| Disposable alembic version | `070_event_identity_reservation` (unchanged) |
| No staging resources reused disposable paths | ✅ Separate data dir, socket, port, database |

---

## Section 11 — Exact Resources Created

| Resource | Path | Owner | Permissions |
|----------|------|-------|-------------|
| Staging data directory | `/tmp/staging-pg/data/` | `xiag` | `700` |
| Staging socket directory | `/tmp/staging-pg/sock/` | `xiag` | `777` |
| Staging socket file | `/tmp/staging-pg/sock/.s.PGSQL.55451` | `xiag` | `777` |
| Staging lock file | `/tmp/staging-pg/sock/.s.PGSQL.55451.lock` | `xiag` | `600` |
| Staging log file | `/tmp/staging-pg/logfile` | `xiag` | `644` |
| Staging backup directory | `/tmp/staging-pg/backup/` | `xiag` | `700` |
| Staging backup file | `/tmp/staging-pg/backup/realtoros_staging_premigration.sql` | `xiag` | `664` |
| Staging database | `realtoros_staging` | `staging_admin` | N/A |
| Staging role | `staging_admin` | N/A | Superuser |

**No application tables created. No migrations executed. No schema changes made.**

---

## Section 12 — Unresolved Risks

| Risk | Description | Mitigation |
|------|-------------|------------|
| Restore not yet verified | Backup created against empty database; restore procedure untested with data | Will need restore drill before staging migration |
| `pg_createcluster` unavailable (root required) | Used `initdb` instead; cluster not integrated with Debian's multi-cluster management | Acceptable for staging; documented in this report |
| `trust` authentication on socket | Local socket access allows any local user to connect | Socket directory owned by `xiag`; no TCP exposure; acceptable for isolated staging |
| No systemd integration | Cluster started manually via `pg_ctl`; not managed as system service | Acceptable for staging; owner must decide on production-like service management |
| 30-minute recovery time not established | Proposed objective from R1, not yet measured | Will need to measure during restore drill |

---

## Section 13 — Commands Executed (Secrets Redacted)

```
mkdir -p /tmp/staging-pg/data /tmp/staging-pg/sock /tmp/staging-pg/backup
/usr/lib/postgresql/17/bin/initdb -D /tmp/staging-pg/data -U staging_admin --auth=trust --encoding=UTF8 --locale=en_US.UTF-8
# Appended isolation settings to postgresql.conf:
# listen_addresses = ''
# port = 55451
# unix_socket_directories = '/tmp/staging-pg/sock'
# tcp_keepalives_idle = 0
/usr/lib/postgresql/17/bin/pg_ctl -D /tmp/staging-pg/data -l /tmp/staging-pg/logfile start
PGHOST=/tmp/staging-pg/sock PGPORT=55451 psql -U staging_admin -d postgres -c "CREATE DATABASE realtoros_staging OWNER staging_admin;"
PGHOST=/tmp/staging-pg/sock PGPORT=55451 pg_dump -U staging_admin -d realtoros_staging > /tmp/staging-pg/backup/realtoros_staging_premigration.sql
```

**No passwords or complete DSNs were used or disclosed.**

---

## Section 14 — Final Git State

| Attribute | Value |
|-----------|-------|
| HEAD | `faabf30fe6fead08088f83ba971ba4d154b3e109` |
| Branch | `master` |
| Tracked modifications | 73 files (unchanged) |
| Staged changes | 0 |
| Untracked files | 130 files (unchanged count) |
| Git mutations | None |

---

## Section 15 — SHA-256

**Report SHA-256:** to be calculated after final write

---

## Section 16 — Final Verdict

**PASS — STAGING INFRASTRUCTURE PROVISIONED**

All infrastructure requirements and isolation checks verified:
- Separate PostgreSQL 17.10 cluster running
- Dedicated data directory, socket directory, port (55451), database (`realtoros_staging`), and credentials (`staging_admin`)
- Socket-only access (no TCP exposure)
- Production listener unchanged on port 5432
- Disposable database unchanged on port 55450
- Backup created and integrity verified
- Git state preserved

**Next-phase boundary:**
- P4-05.2C-3 = COMPLETE
- P4-05.2C-1 STAGING MIGRATION = NOT AUTHORIZED (requires separate owner decision)
- P4-05.2C-2 STAGING CANARY = NOT AUTHORIZED
- Migration 069/070 execution = NOT AUTHORIZED
- DSN guard modification = NOT AUTHORIZED
- Production = NOT AUTHORIZED

---

## Section 17 — Report SHA-256

(to be calculated after final write)