# CodeClan Database Backup & Recovery Guide

This document describes CodeClan's persistent database backup architecture, 3-level verification model, retention rules, and safe disaster recovery procedures for both Windows Docker Desktop development and Linux production deployments.

---

## 1. Architecture & Persistent Storage

- **Container Backup Path**: `/backups` (configured via `BACKUP_DIR=/backups`).
- **Docker Named Volume**: `codeclan_backups` (mounted at `/backups` exclusively on the `backend` service in both `docker-compose.yml` and `docker-compose.prod.yml`).
- **Runtime User & Permissions**: The backend runs as unprivileged `appuser` (`UID 10001`, `GID 10001`). `/backups` is created in `backend/Dockerfile` owned by `appuser:appuser` with mode `0750`, and backup files are written with mode `0640`. Never run the backend as `root` or apply `chmod 777`.
- **Lifecycle Independence**: `codeclan_backups` is independent of the backend container lifecycle. Rebuilding (`docker compose up -d --build`), restarting (`docker compose restart backend`), or recreating (`docker compose up -d --force-recreate backend`) preserves all backups.
- **Volume Preservation Warning**: **NEVER run `docker compose down -v` or `docker volume rm codeclan_backups`** in production—`-v` deletes named volumes! Use `docker compose down` (without `-v`) for routine stops.

### Important Disaster Recovery Distinction
A Docker named volume protects backups against backend container removal and rebuilds, but **does not protect against physical server disk failure, ransomware, or accidental volume deletion**. For production, configure off-server encrypted backups using `BACKUP_REMOTE_SYNC_CMD` (for example `rclone copy {file} remote:codeclan-backups-encrypted/` to S3-compatible object storage or an independent backup server).

---

## 2. Backup Naming Convention & Metadata

Every MySQL backup produces three files inside `/backups`:

1. `codeclan_db_backup_YYYYMMDD_HHMMSS.sql.gz` — gzip-compressed logical MySQL dump (`--single-transaction --routines --triggers --events --default-character-set=utf8mb4 --no-tablespaces`).
2. `codeclan_db_backup_YYYYMMDD_HHMMSS.sql.gz.sha256` — SHA-256 digest sidecar.
3. `codeclan_db_backup_YYYYMMDD_HHMMSS.sql.gz.meta.json` — verification metadata (database ID, timestamps, file size, SHA-256, Level 1/2/3 verification results).

Metadata is never trusted on its own: every purge gate re-verifies the actual file on disk.

---

## 3. Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `BACKUP_DIR` | `/backups` | Persistent backup directory inside container |
| `BACKUP_RETENTION_DAILY` | `7` | Keep latest N daily backups |
| `BACKUP_RETENTION_WEEKLY` | `4` | Keep latest N weekly backups |
| `BACKUP_RETENTION_MONTHLY` | `3` | Keep latest N monthly backups |
| `BACKUP_RESTORE_USER` | `root` (dev) / least-privilege user (prod) | Account used ONLY for isolated Level-3 restore drills |
| `BACKUP_RESTORE_PASSWORD` | — | Password passed strictly via child `MYSQL_PWD` env var (never CLI args or logs) |
| `BACKUP_REMOTE_SYNC_CMD` | *(empty)* | Optional off-server sync command (`{file}` replaced with backup path) |
| `REQUIRE_RESTORE_TEST_FOR_PURGE` | `false` | Set `true` to require Level-3 restore verification before destructive purges |

---

## 4. Multi-Level Verification Model

1. **Level 1 — File Integrity**: Confirms file exists in `/backups`, size > 0, gzip CRC decompression succeeds, and live SHA-256 matches `.sha256`.
2. **Level 2 — Database Dump Validation**: Confirms required `CREATE TABLE` definitions (`users`, `problems`, `submissions`, `courses`, `course_memberships`, `course_activities`), data/schema statements, and `-- Dump completed` trailer are present.
3. **Level 3 — Isolated Restoration Test**: Creates a temporary database (`codeclan_restore_drill_<timestamp>`), restores the `.sql.gz` dump into it, verifies core tables and row counts, records the result, and drops the temporary database in a `finally` block. **Never modifies the live database.**

---

## 5. Retention Policy Rules

Retention keeps the latest **7 daily**, **4 weekly**, and **3 monthly** verified backups (configurable). Safety guarantees:
- Never deletes the only verified backup.
- Never deletes a backup referenced by a pending or running deletion job.
- Never deletes a backup whose restoration test failed (retained for investigation).
- Logs every pruned backup in `audit_logs` (`database_backup_retention_pruned`).

---

## 6. Safe Recovery Procedure

> **WARNING**: Never overwrite a live production database without first taking a snapshot of its current state and verifying the target backup in an isolated database.

### Step 1: Locate & Verify a Backup
```bash
docker compose exec backend ls -lh /backups
docker compose exec backend python scripts/db_backup.py verify /backups/codeclan_db_backup_YYYYMMDD_HHMMSS.sql.gz
```

### Step 2: Run an Isolated Restoration Drill (Non-Destructive)
```bash
docker compose exec backend python scripts/db_backup.py test-restore /backups/codeclan_db_backup_YYYYMMDD_HHMMSS.sql.gz
```
Confirm it prints `OK test-restore drill passed & cleaned up` and expected row counts.

### Step 3: Restore to a Replacement Database (Approved Recovery Scenario)
1. Stop write traffic (`docker compose stop backend grader report-worker`).
2. Create a fresh replacement database (e.g., `codeclan_recovered`) and restore into it:
   ```bash
   docker compose exec mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -u root -e "CREATE DATABASE codeclan_recovered CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"'
   docker compose exec backend python scripts/db_backup.py restore /backups/codeclan_db_backup_YYYYMMDD_HHMMSS.sql.gz --target-url "mysql+pymysql://codeclan_user:${MYSQL_PASSWORD}@mysql:3306/codeclan_recovered?charset=utf8mb4" --yes
   ```
3. Verify schema (`alembic_version`) and core table row counts (`users`, `courses`, `submissions`).
4. Point `MYSQL_DATABASE` / `DATABASE_URL` to the verified replacement database (or perform an approved maintenance swap) and restart services (`docker compose up -d backend grader report-worker`).
5. Verify `/health`, admin login, student roster, and leaderboard loading.


---

## 7. Production Hardening: Least-Privilege Restore Account, Off-Server Sync & Daily Scheduler

### Provision Least-Privilege Restore Account (No MySQL `root` for Restore Drills)
Run once after MySQL is initialized (requires `MYSQL_ROOT_PASSWORD` and `BACKUP_RESTORE_PASSWORD` >= 12 chars):
```bash
docker compose -f docker-compose.prod.yml exec -T -e MYSQL_ROOT_PASSWORD="$MYSQL_ROOT_PASSWORD" backend python scripts/provision_restore_user.py
```
This creates `codeclan_restore_tester` with privileges restricted **strictly** to `` `codeclan_restore_drill_%`.* `` and **zero privileges** on the live `codeclan` database.

### Configure Independent Off-Server Backup
Set `BACKUP_OFFSITE_TYPE` to one of:
- `mounted_path` + `BACKUP_OFFSITE_DIR=/mnt/offsite-backups/codeclan` (independently mounted NFS/SMB/backup server; post-transfer SHA-256 verified).
- `s3_compatible` + `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET`, `BACKUP_S3_ACCESS_KEY`, `BACKUP_S3_SECRET_KEY` (self-hosted MinIO, Backblaze B2, Cloudflare R2, or AWS S3 over HTTPS; signed `PUT` + `HEAD` verification).
- `rclone_cmd` + `BACKUP_REMOTE_SYNC_CMD` + `BACKUP_REMOTE_VERIFY_CMD`.

### Strict Production Deletion Protection
`docker-compose.prod.yml` sets `REQUIRE_RESTORE_TEST_FOR_PURGE=true` by default so permanent clan deletion and graduated batch purging are strictly blocked unless the backup passes all 6 gates **plus** Level-3 isolated restoration verification.
