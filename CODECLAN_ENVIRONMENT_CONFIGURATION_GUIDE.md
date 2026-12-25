# CodeClan Environment Configuration Guide (Department Email, Gemini API & Security Secrets)

This guide explains how to configure all environment variables for CodeClan's production college department LAN deployment, including migrating from personal credentials to **department-controlled SMTP email** and a **department-owned Google Gemini API key**.

> **Security Rule:** Never commit `.env` or `backend/.env` to Git. Never place secrets in `VITE_*` frontend variables. Never share screenshots or logs containing real passwords or API keys.

---

## 1. Environment Separation

| Environment | Compose File | Database Name | `EXECUTION_ENV` | Sandbox Runtime |
| --- | --- | --- | --- | --- |
| **Development** | `docker-compose.yml` | `codeclan` | `development` | `runc` fallback allowed (Windows/macOS/Linux) |
| **Staging** | `docker-compose.prod.yml` | `codeclan_staging` | `production` | `runsc` (gVisor) required |
| **Production (Department LAN)** | `docker-compose.prod.yml` | `codeclan_prod` | `production` | `runsc` (gVisor) required (fails closed) |

Keep separate `.env` files per host/environment. `.gitignore` already excludes `.env` and `.env.*` (except `.env.example`).

---

## 2. Core Secrets & Authentication

Generate two **distinct** cryptographically random secrets (>= 32 characters each):

```bash
python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print('GRADER_INTERNAL_TOKEN=' + secrets.token_urlsafe(48))"
```

| Variable | Required in Prod | Description |
| --- | --- | --- |
| `SECRET_KEY` | **Yes** | Signs user session JWTs (`backend` only). Production refuses to start if unset, `< 32` chars, or a placeholder. |
| `GRADER_INTERNAL_TOKEN` | **Yes** | Authenticates `backend -> grader` internal RPC. Must be different from `SECRET_KEY`. |
| `TOKEN_TTL_SECONDS` | Optional (`28800`) | Access token lifetime in seconds (default 8 hours in prod). |
| `INVITE_TTL_HOURS` | Optional (`72`) | Validity window for one-time account activation & password-reset codes. |
| `MYSQL_DATABASE` | **Yes** | Production database name (e.g., `codeclan_prod`). |
| `MYSQL_USER` | **Yes** | Application MySQL user (e.g., `codeclan_app`). |
| `MYSQL_PASSWORD` | **Yes** | URL-safe strong password (letters, digits, `-`, `_`). |
| `MYSQL_ROOT_PASSWORD` | **Yes** | Strong MySQL root password (used only for DB administration, never by the app). |

---

## 3. Department Email (SMTP) Migration

### Current Audit Findings
- All SMTP settings are read strictly from backend environment variables in `backend/app/mailer.py`.
- **Zero personal email addresses or SMTP passwords exist in tracked source code.** Personal credentials existed only in the local untracked `.env` file.
- **No plaintext permanent passwords are ever emailed.** CodeClan issues single-use, expiring activation/reset codes (stored as SHA-256 digests in `users.invite_token_hash`), and students choose their own strong password on first activation.

### Required SMTP Environment Variables

```env
SMTP_HOST=smtp.yourcollege.edu
SMTP_PORT=587
SMTP_USER=codeclan-noreply@yourcollege.edu
SMTP_PASSWORD=REPLACE_WITH_DEPARTMENT_APP_OR_SMTP_PASSWORD
SMTP_FROM=CodeClan Department Portal <codeclan-noreply@yourcollege.edu>
SMTP_USE_TLS=true
SMTP_USE_SSL=false
SMTP_TIMEOUT_SECONDS=10
APP_PUBLIC_URL=https://codeclan.yourcollege.edu
```

### Provider Examples

#### Option A: Official Institutional SMTP Relay (Recommended)
Request a dedicated service mailbox or SMTP relay account (e.g., `codeclan-noreply@college.edu`) from your college IT department:
- `SMTP_HOST`: Institutional mail server (e.g., `smtp.office365.com` or `mail.college.edu`)
- `SMTP_PORT`: `587` (`SMTP_USE_TLS=true`, `SMTP_USE_SSL=false`) or `465` (`SMTP_USE_TLS=false`, `SMTP_USE_SSL=true`)
- `SMTP_USER` / `SMTP_PASSWORD`: Service mailbox credentials or SMTP relay app password

#### Option B: Google Workspace / Department Gmail Account
1. Create a department-owned account (e.g., `aids.codeclan@college.edu`).
2. Enable **2-Step Verification** on the Google account.
3. Generate a 16-character **App Password** (Google Account → Security → App passwords).
4. Set:
   ```env
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_USER=aids.codeclan@college.edu
   SMTP_PASSWORD=xxxx xxxx xxxx xxxx
   SMTP_FROM=CodeClan AIDS Dept <aids.codeclan@college.edu>
   SMTP_USE_TLS=true
   SMTP_USE_SSL=false
   ```

### Validating SMTP Configuration (Without Exposing Secrets)
1. **Check integration health (Admin-only):**
   ```bash
   curl -H "Authorization: Bearer <ADMIN_TOKEN>" http://127.0.0.1:8000/admin/integrations/health
   ```
   Returns `smtp.configured`, `host`, `port`, `from_address`, `transport`, `auth_mode`, and `warnings` — never returns `SMTP_PASSWORD`.
2. **Run live SMTP connectivity + test email check (Admin-only, audited):**
   ```bash
   curl -X POST -H "Authorization: Bearer <ADMIN_TOKEN>" \
     -H "Content-Type: application/json" \
     -d '{"send_test_email": true, "recipient_email": "admin@yourcollege.edu"}' \
     http://127.0.0.1:8000/admin/integrations/smtp/test
   ```
3. **Graceful fallback:** If `SMTP_HOST` is blank or the mail server is temporarily unreachable, account provisioning and password resets still succeed and return a one-time manual code fallback on screen for the administrator/teacher.

---

## 4. Department Google Gemini API Key Migration (AI Mentor)

### Current Audit Findings
- All Gemini calls run exclusively on the backend (`backend/app/services/gemini_mentor.py` via `backend/app/routers/ai_mentor.py`).
- **Zero API keys exist in tracked source files or frontend JavaScript.**
- The AI Mentor has zero access to Docker or the grading engine.
- If `GEMINI_API_KEY` is missing, invalid, rate-limited, or Google's API is unreachable, `/ai-mentor/*` returns clean `503`/`429`/`504` responses while **all core CodeClan features (login, courses, coding execution, grading, reports, backups) continue working unaffected**.

### Required Gemini Environment Variables

```env
GEMINI_API_KEY=REPLACE_WITH_DEPARTMENT_GEMINI_API_KEY
GEMINI_MODEL=gemini-2.5-flash
GEMINI_TIMEOUT_SECONDS=30
GEMINI_MAX_OUTPUT_TOKENS=1536
GEMINI_MAX_PROMPT_CHARS=8000
MENTOR_RATE_LIMIT_PER_MIN=10
MENTOR_DAILY_LIMIT_PER_USER=60
```

> **Important:** There is **no fallback** to any personal API key. If `GEMINI_API_KEY` is empty or a placeholder (`your_*`, `change-me*`), AI Mentor is cleanly disabled.

### Replacing with a Department-Owned Gemini Key
1. Sign in to Google AI Studio (`https://aistudio.google.com/`) using a **department-owned Google account** (or Google Cloud project owned by the college).
2. Create an API key restricted to the Generative Language API and set billing/quota caps as desired.
3. Update `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env` on the server.
4. Restart only the backend service:
   ```bash
   docker compose -f docker-compose.prod.yml up -d --no-deps backend
   ```
5. Verify via the admin-only health & live test endpoints:
   ```bash
   curl -H "Authorization: Bearer <ADMIN_TOKEN>" http://127.0.0.1:8000/admin/integrations/health
   curl -X POST -H "Authorization: Bearer <ADMIN_TOKEN>" http://127.0.0.1:8000/admin/integrations/gemini/test
   ```

---

## 5. LAN Network, CORS & HTTPS Variables

### Recommended: HTTPS on LAN (via Caddy `--profile https`)
```env
DOMAIN=codeclan.college.edu
ACME_EMAIL=it-admin@college.edu
CORS_ORIGINS=https://codeclan.college.edu
APP_PUBLIC_URL=https://codeclan.college.edu
COOKIE_SECURE=true
ALLOW_PRIVATE_LAN_HTTP=false
FRONTEND_BIND_HOST=127.0.0.1
```

### Fallback: Private College LAN Plain HTTP (No TLS Certificate Available)
Only use this on an isolated private campus LAN (`10.x.x.x`, `172.16-31.x.x`, `192.168.x.x`, or `.lan`/`.local`). Public internet HTTP and `*` wildcards remain strictly blocked.
```env
CORS_ORIGINS=http://192.168.1.50:5173
APP_PUBLIC_URL=http://192.168.1.50:5173
ALLOW_PRIVATE_LAN_HTTP=true
COOKIE_SECURE=false
FRONTEND_BIND_HOST=0.0.0.0
FRONTEND_PORT=5173
```

---

## 6. Backup, Retention & Off-Site Variables

```env
BACKUP_DIR=/backups
BACKUP_RETENTION_DAILY=7
BACKUP_RETENTION_WEEKLY=4
BACKUP_RETENTION_MONTHLY=3
REQUIRE_RESTORE_TEST_FOR_PURGE=true
BACKUP_RESTORE_USER=codeclan_restore_tester
BACKUP_RESTORE_PASSWORD=REPLACE_WITH_DEDICATED_RESTORE_PASSWORD
BACKUP_SCHEDULER_ENABLED=true
BACKUP_SCHEDULE_TIMEZONE=Asia/Kolkata
BACKUP_SCHEDULE_HOUR=2
BACKUP_SCHEDULE_MINUTE=0
BACKUP_RESTORE_TEST_INTERVAL_DAYS=1
# Off-site target: none | mounted_path | s3_compatible | rclone_cmd
BACKUP_OFFSITE_TYPE=mounted_path
BACKUP_OFFSITE_DIR=/mnt/department-nas/codeclan-backups
```

---

## 7. Rotating Credentials Safely

| Credential | Rotation Procedure |
| --- | --- |
| `SMTP_PASSWORD` | Generate new App Password / SMTP secret → update `.env` → `docker compose -f docker-compose.prod.yml up -d --no-deps backend` → test with `POST /admin/integrations/smtp/test` → revoke old password. |
| `GEMINI_API_KEY` | Create new key in department Google AI Studio → update `.env` → restart `backend` → test with `POST /admin/integrations/gemini/test` → delete old key. |
| `GRADER_INTERNAL_TOKEN` | Generate new 48-byte token → update `.env` → restart `backend` and `grader` together (`docker compose -f docker-compose.prod.yml up -d --no-deps backend grader`). |
| `SECRET_KEY` | Generate new 48-byte key → update `.env` → restart `backend` (all existing user sessions will cleanly log out and require re-login). |
