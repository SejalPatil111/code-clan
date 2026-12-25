# CODECLAN — BACKUP AND RECOVERY VERIFICATION REPORT

**Audit & Remediation Date:** 2026-12-25  
**Scope:** Automated Daily Scheduling, MySQL Backup Generation, Level 1–3 Verification, Least-Privilege Restore User, Retention Policy, Container Persistence, Off-Site Sync, Purge Safeguards, and Failure Recovery.

---

## 1. VERIFICATION MATRIX (POST-REMEDIATION)

| Check | Verdict | Evidence |
| --- | --- | --- |
| Automated Daily Scheduling (`02:00 Asia/Kolkata`) | **PASS** | `backup_scheduler.py` persists state in `/backups/.scheduler_state.json`, recovers missed daily runs, and uses cross-process `fcntl.flock` (`/backups/.scheduler.lock`) + post-lock date re-check for multi-worker `uvicorn --workers 2` safety. |
| MySQL Backup Generation (`mysqldump` -> `.sql.gz`) | **PASS** | Verified live backup `codeclan_db_backup_20261225_162002.sql.gz` (`30,976` bytes) in `/backups` named volume `codeclan_backups`. |
| Level 1: Gzip Integrity & SHA-256 Checksum | **PASS** | Live `verify_level1_file_integrity()` -> `verified` (SHA-256 match + full gzip CRC stream check). |
| Level 2: SQL Dump Structure & Trailer Validation | **PASS** | Live `verify_level2_dump_validation()` -> `verified` (all required tables + `alembic_version` + `Dump completed` trailer). |
| Level 3: Isolated MySQL Restore Drill | **PASS** | Re-verified post-remediation (`database.py` pool changes active): restored into temporary `codeclan_restore_drill_*` DB in **`3.25s`** (`users=52, courses=3, course_memberships=63, problems=49, submissions=105, alembic_version=1`), temp DB dropped (`isolated_temp_db_cleaned_up=true`), `live_database_untouched=true`, logged to `audit_logs`. |
| Least-Privilege Restore Account Permissions | **PASS** | `codeclan_restore_tester@%` strictly scoped to `` `codeclan_restore_drill_%`.* ``; MySQL rejected live DB access (`1044 Access denied to database 'codeclan'`). `provision_restore_user.py` supports interactive `getpass` prompt under `docker-compose.prod.yml`. |
| Retention Policy & Purge Safeguards | **PASS** | `7 daily / 4 weekly / 3 monthly`, protects only verified backup / job-referenced / failed-restore backups; `REQUIRE_RESTORE_TEST_FOR_PURGE=true` in prod. |
| Backup Persistence Across Container Restart | **PASS** | Re-verified post-remediation: `docker restart codeclan-backend-1` -> `/health 200`, configurable pool active, all backups intact on `codeclan_backups`. |
| Off-Site Backup Synchronization | **MANUAL REQUIRED** | `backup_offsite.py` supports `mounted_path`, `s3_compatible` (SigV4 + HEAD check), and `rclone_cmd`. Currently `BACKUP_OFFSITE_TYPE=none` (`offsite_status: not_configured`). **Not production-ready until connected and live-verified against a real college NAS or S3 bucket.** |
| Controlled Service Failure & Recovery Drills | **PASS** (host reboot `MANUAL REQUIRED`) | Verified Redis outage -> `memory_fallback` -> auto-recovery; Grader restart -> `200`; Backend restart (post-remediation) -> `200` + backups intact. Full Ubuntu server reboot test `MANUAL REQUIRED`. |

---

## 2. MANDATORY PRODUCTION ACTION BEFORE GO-LIVE `[MANUAL REQUIRED]`

Configure **one** independent off-server backup target in production `.env` and confirm `offsite_status: "verified"` after a live backup cycle:
- **Option A (College NAS / NFS / SMB):** `BACKUP_OFFSITE_TYPE=mounted_path`, `BACKUP_OFFSITE_DIR=/mnt/offsite-backups/codeclan` (mounted into `backend`).
- **Option B (MinIO / Backblaze B2 / Cloudflare R2 / AWS S3):** `BACKUP_OFFSITE_TYPE=s3_compatible` + `BACKUP_S3_ENDPOINT`, `BACKUP_S3_BUCKET`, `BACKUP_S3_ACCESS_KEY`, `BACKUP_S3_SECRET_KEY`.
- **Option C (rclone):** `BACKUP_OFFSITE_TYPE=rclone_cmd` + `BACKUP_REMOTE_SYNC_CMD` and `BACKUP_REMOTE_VERIFY_CMD`.
