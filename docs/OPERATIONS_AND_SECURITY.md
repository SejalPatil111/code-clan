# CodeClan Operations, Configuration & Security Guide

This document covers configuring **Gemini AI Mentor**, **SMTP email delivery**, **Redis rate limiting**, **Alembic migrations & MySQL backups**, and **Docker sandbox execution security** (Development vs Production Linux with gVisor).

---

## 1. Google Gemini Flash AI Mentor (Phase 6)

CodeClan's AI Mentor runs strictly on the FastAPI backend using the official `google-genai` Python SDK. The API key is never exposed to the React frontend, and the AI Mentor has zero access to the Docker socket or grading engine.

### Configuration (`backend/.env` or root `.env`)
```env
GEMINI_API_KEY=your_google_ai_studio_key
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_TIMEOUT_SECONDS=30
GEMINI_MAX_OUTPUT_TOKENS=1536
GEMINI_MAX_PROMPT_CHARS=8000
MENTOR_RATE_LIMIT_PER_MIN=10
MENTOR_DAILY_LIMIT_PER_USER=60
```

- **Privacy**: Every conversation in `mentor_conversations` / `mentor_messages` is scoped to `current_user.id`. Teachers and admins cannot access students' private AI Mentor chats.
- **Free-tier quotas**: Google AI Studio free-tier quotas are limited and intended for development and college project demonstrations. HTTP 429 quota errors are caught and shown as friendly notices.

---

## 2. SMTP Email Delivery (Phase 3)

Account invitations and password-reset codes can be emailed automatically via SMTP. When `SMTP_HOST` is unset (or if delivery fails), CodeClan gracefully falls back to displaying the one-time code on screen.

### Gmail SMTP Example (`backend/.env`)
1. Enable 2-Step Verification on the Google account.
2. Create an **App Password** under Google Account → Security → App Passwords.
3. Configure:
```env
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your_account@gmail.com
SMTP_PASSWORD=your_16_char_app_password
SMTP_FROM=CodeClan <your_account@gmail.com>
SMTP_USE_TLS=true
SMTP_USE_SSL=false
APP_PUBLIC_URL=http://localhost:5173
```
- Credentials and one-time codes are never logged or exposed in frontend code.

---

## 3. Database Migrations (Alembic) & MySQL Backups (Phase 8)

Schema changes are managed by Alembic (`backend/alembic/`). Existing pre-Alembic databases are safely caught up and stamped at baseline `0001` without losing data.

### Running Migrations Manually
```powershell
cd backend
.\venv\Scripts\python.exe scripts\db_upgrade.py status
.\venv\Scripts\python.exe scripts\db_upgrade.py upgrade
# Rollback one revision (where safe):
.\venv\Scripts\python.exe scripts\db_upgrade.py downgrade -1
```
Set `AUTO_MIGRATE=false` if you prefer to run migrations manually rather than on API startup.

### Backup, Verify & Restore (`mysqldump`)
Always store backups **outside** disposable containers and outside Git (`BACKUP_DIR`).

**Windows Local MySQL:**
```powershell
cd backend
$env:BACKUP_DIR = "C:\codeclan-backups"
.\venv\Scripts\python.exe scripts\db_backup.py backup
.\venv\Scripts\python.exe scripts\db_backup.py verify C:\codeclan-backups\codeclan-YYYYMMDD-HHMMSS.sql.gz
.\venv\Scripts\python.exe scripts\db_backup.py restore C:\codeclan-backups\codeclan-YYYYMMDD-HHMMSS.sql.gz
```

**Docker Compose MySQL:**
```powershell
$env:BACKUP_MODE = "docker"
$env:BACKUP_DIR = "C:\codeclan-backups"
.\venv\Scripts\python.exe scripts\db_backup.py backup
```
- Passwords are passed to `mysqldump`/`mysql` via child-process `MYSQL_PWD` (never on the command line or in logs).
- `verify` validates the gzip stream CRC, checks for the `Dump completed` trailer, and verifies core table definitions.

---

## 4. Optional Redis Shared Rate Limiting (Phase 10)

For a single-worker local demo, CodeClan uses fast in-memory sliding windows and failure lockouts with zero extra infrastructure.

When scaling horizontally (`uvicorn main:app --workers 4` or multiple replicas), configure Redis:
```env
REDIS_URL=redis://localhost:6379/0
REDIS_RATE_LIMIT_PREFIX=codeclan:rl:
```
- Applied to login attempts/lockouts, registration/invite claims, code submissions, sample runs, AI Mentor requests, and proctoring events.
- If Redis becomes unreachable at runtime, limiters automatically degrade to in-memory counters and log a throttled warning rather than failing requests.

---

## 5. Authentication & Cookie Security (Phase 9)

- Browser sessions use `HttpOnly`, `SameSite=Lax` cookies (`codeclan_session`), with `Secure` automatically enabled when `EXECUTION_ENV=production`.
- Mutating cookie-authenticated requests (`POST`, `PUT`, `PATCH`, `DELETE`) require double-submit CSRF verification via the `X-CSRF-Token` header matching the `codeclan_csrf` cookie.
- Access tokens are no longer stored in `localStorage`.
- Password changes, password resets, role changes, `/auth/logout-all`, and admin account deactivation increment `users.token_version`, immediately invalidating all previously issued tokens.
- Programmatic Bearer token authentication remains supported for API clients and automated tests.

---

## 6. Docker Sandbox Execution Security Review (Phase 11)

Verified in `backend/app/grading/sandbox.py`, `backend/policy_proxy/policy.py`, `docker-compose.yml`, and `docker-compose.prod.yml`:

| Control | Implementation | Status |
|---------|----------------|--------|
| CPU & memory limits | `--memory <N>m --memory-swap <N>m --cpus 0.5 --pids-limit 64 --ulimit nofile/fsize/core` | Verified |
| Execution timeouts | Wall-clock `SANDBOX_RUN_TIMEOUT` (3s) & `SANDBOX_COMPILE_TIMEOUT` (10s) + container kill | Verified |
| Network isolation | `--network none --ipc none` | Verified |
| Filesystem isolation | `--read-only` rootfs, bounded `--tmpfs /work` & `--tmpfs /tmp:noexec`, zero host bind mounts, `--user 65534:65534`, `--cap-drop ALL`, `--security-opt no-new-privileges` | Verified |
| Temp file & container cleanup | `docker rm -f` always runs in `finally` + orphan container sweep | Verified |
| Docker socket restriction | Only `docker-socket-proxy` mounts `/var/run/docker.sock:ro`; `grader` connects over internal `docker_proxy_net` and every `POST /containers/create` JSON body is validated by `policy_proxy/policy.py`; `backend` & `AI Mentor` have zero Docker access | Verified |

### Development (Windows Docker Desktop) vs Production (Linux + gVisor `runsc`)

- **Windows Docker Desktop (`EXECUTION_ENV=development`)**: Uses the `runc` fallback (`SANDBOX_ALLOW_DEV_FALLBACK=true`) because gVisor (`runsc`) is Linux-only. Suitable for local development and college demos, **NOT** multi-tenant hostile production.
- **Production Linux (`EXECUTION_ENV=production`)**:
  1. Provision a Linux host (Ubuntu/Debian) and run `sudo bash scripts/install-gvisor-linux.sh` to install and register the `runsc` runtime in `/etc/docker/daemon.json`.
  2. Set `EXECUTION_ENV=production`, `SANDBOX_RUNTIME=runsc`, `SANDBOX_REQUIRE_GVISOR=true`, `SANDBOX_ALLOW_DEV_FALLBACK=false`, `PROXY_ALLOWED_RUNTIMES=runsc`.
  3. Deploy using `docker compose -f docker-compose.prod.yml up -d --build`.
  4. Confirm `/execution/security-status` reports `gvisor_verified: true` and `production_secure: true`. The grader fails closed if `runsc` cannot be verified in production.
