# CodeClan Security Remediation – Phase 1 Report

Branch: `security/phase-1-auth-hardening` (not pushed, not merged). Phase 2 has **not** been started.

## 1. Modified / added files

| File | Change |
|---|---|
| `backend/app/secrets_config.py` (new) | Central secret loading; production fail-closed validation; placeholder list; constant-time token compare |
| `backend/app/auth.py` | `SECRET_KEY` now from `secrets_config` (no hardcoded fallback); `require_admin`; invite-code helpers |
| `backend/app/grading/worker.py` | Separate `GRADER_INTERNAL_TOKEN`; `hmac.compare_digest` instead of `!=`; no longer reads `SECRET_KEY` |
| `backend/app/models.py` | `User.invite_token_hash`, `User.invite_expires_at` (nullable) |
| `backend/app/schemas.py` | `RegisterRequest` (role no longer honoured, optional `invite_code`), `UserProvisionResponse`, `LeaderboardEntry.email` optional |
| `backend/main.py` | All endpoint fixes below + idempotent `ALTER TABLE` for the 2 new columns |
| `docker-compose.yml`, `docker-compose.prod.yml` | `GRADER_INTERNAL_TOKEN` passed to backend and grader; grader no longer receives `SECRET_KEY` |
| `.env.example` | Documents `GRADER_INTERNAL_TOKEN`, `INVITE_TTL_HOURS`, `ALLOW_INSECURE_DEV_SECRETS` (placeholders only) |
| `frontend/src/components/LoginPage.jsx`, `frontend/src/api.js`, `frontend/src/App.jsx` | Teacher option removed from public sign-up; optional invitation-code field; leaderboard tolerates hidden email |
| `backend/tests/security/` (new: `conftest.py`, 4 test modules) | 97 regression tests |

Not touched: Docker sandbox, `sandbox.py`, evaluators, policy proxy, grading logic.

## 2. Vulnerabilities fixed

1. **Teacher/admin self-registration.** `POST /auth/register` now always creates a student. `role` of teacher/admin (any case) → 403.
2. **Claiming pre-seeded accounts (NULL password).** Requires a valid, unexpired, one-time invite code; role/name are never taken from the request. Existing accounts with a password can't be modified.
3. **Provisioning.** `POST /users` was already teacher-protected; now it creates a passwordless account + one-time invite (digest stored only; plaintext returned once), email handled case-insensitively, and **only admins can create admins**. New `POST /users/{id}/invite` re-issues an invite for passwordless accounts (migration path). `POST /Users` (capital U) is not a route (404/405); no endpoint can change a role.
4. **User directory.** `GET /users` is teacher/admin only; teachers see students only, admins see all. `GET /users/{id}`: self, or student record for staff, admin anything; students get 403 for others.
5. **Unauthenticated endpoints (SEC-001).** Auth now required for `/problems*`, `/assignments*`, `/coding-tests*`, `/leaderboard`, `/environments`. `/execution/security-status` and `/execution/metrics` are teacher/admin only (and the error path no longer leaks internal host/exception text).
   * Students: assignments filtered to their own; `student_id` query param ignored; classmate roster/emails stripped; coding-test `my_status` always the caller's.
   * Problems/test questions belonging to a coding test that has **not started** are hidden from students (404 on detail/datasets/run-samples/submit; omitted from lists; test `problems` list empty). Still visible if the problem is also in a started test or the student's own assignment.
   * Leaderboard: emails shown only to teachers/admins.
6. **Secrets.** No hardcoded fallback. Production (`EXECUTION_ENV=production` or `APP_ENV=production`) refuses to start unless `SECRET_KEY` and `GRADER_INTERNAL_TOKEN` are set, ≥32 chars, not known placeholders, and different from each other. Backend→Grader now uses `GRADER_INTERNAL_TOKEN`; the grader rejects the signing key.

## 3. Tests

| Command | Result |
|---|---|
| `cd backend; python -m pytest tests/security -q` (offline, throw-away SQLite) | **97 passed** (~87 s) |
| `vite build` (frontend) | passed |
| `docker compose -f docker-compose.yml config` | valid |
| `docker compose -f docker-compose.prod.yml config` | fails without `GRADER_INTERNAL_TOKEN` (intended) |

Covered: student register OK; teacher/admin role rejected; pre-seeded claim blocked (no/wrong/expired invite, case variants); teacher login still works; invite activation flow, one-time use; directory 401/403/200 matrix; 401 for all listed endpoints; students 403 on teacher endpoints; student-ID manipulation; hidden test cases not leaked; pre-start questions hidden; production refuses unset/default/placeholder/short/shared secrets, starts with valid ones; grader accepts only the internal token (signing key → 403); backend sends the internal token.

## 4. NOT tested (be aware)

* **Not run:** live-stack checks – real MySQL, Docker sandbox execution, actual Backend→Grader HTTP call across containers, and the existing `test_feature_improvements.py` / `test_security_verification.py` / `test_universal_engine.py` / `test_workspace_improvements.py` suites (they need the running Docker stack and I did not start it or touch your database). Grader RPC auth was tested against the real handler class with a fake executor, not a real sandbox.
* Task 6 workflows 1–10 and 13 were exercised only at API level through the offline suite (student register/login, teacher login, problem list, assignment/test create + view via authorization tests, leaderboard, teacher roster 401/403). **Browser/UI dashboards were not manually exercised.** Workflows 11–12 (grader communication, Docker sandbox) are **unverified end to end** – please run the commands below.
* Idempotent `ALTER TABLE` migration verified only on SQLite (new tables) – MySQL syntax is standard `ADD COLUMN … NULL`, but unverified.

## 5. Remaining concerns / impact notes

* **Pre-seeded NULL-password accounts can no longer self-activate.** A teacher/admin must call `POST /users/{id}/invite` and hand over the code. Existing accounts with passwords, including teachers, are unaffected. If no admin/teacher can log in to issue invites, do it with a one-off DB/script – tell me and I'll provide one.
* **First admin:** there is no UI to create an admin; seed one directly in the DB (with invite) if needed.
* Frontend has no UI yet for teachers to provision/invite (API only). Teacher sign-up in the UI is gone.
* Bank problems that are *also* placed in a future coding test are hidden from student practice until the test starts.
* Teachers can still see all students (no department model exists in the schema).
* Tokens stay HS256 custom tokens, 24 h, no revocation; no login rate-limiting; role in token not re-checked beyond DB lookup (DB role is used, good).
* Not covered in Phase 1: CORS, submissions/practicals review for IDOR beyond the guards added, dataset downloads, XSS/headers, `.env` hygiene (`.env` is git-ignored; I did not read or print it).

## 6. Environment changes

| Variable | Where | Notes |
|---|---|---|
| `GRADER_INTERNAL_TOKEN` | backend + grader | **New.** Required in prod compose (strict). Dev compose falls back to a documented dev-only token (rejected in production). Must differ from `SECRET_KEY`. |
| `SECRET_KEY` | backend only | Grader no longer receives it. Prod: ≥32 random chars, not a placeholder. |
| `INVITE_TTL_HOURS` | backend | optional, default 72 |
| `ALLOW_INSECURE_DEV_SECRETS` | non-Docker dev | optional; ignored in production |

I did **not** modify your `.env`/`backend/.env`. **Consequences:** your existing `SECRET_KEY` keeps working in dev (existing logins stay valid). If it is still the old placeholder, it will be rejected in production. Without `GRADER_INTERNAL_TOKEN`, dev compose uses the dev-only token; non-Docker dev without it uses a random per-process value (then a separate grader gets 403 – set the variable in both places).
Safe update: generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"` (twice – one per variable), add to `.env`, run `docker compose up -d --build backend grader`. Rotating `SECRET_KEY` logs everybody out (harmless).

## 7. Commands

```powershell
# Regression tests (offline)
cd backend
python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt pytest httpx
.\.venv\Scripts\python -m pytest tests/security -v

# Run the stack (dev)  - add GRADER_INTERNAL_TOKEN to .env first (recommended)
docker compose up -d --build
docker compose logs backend grader --tail 50

# Live checks (replace values)
curl -i http://localhost:8000/problems                              # 401
curl -i -X POST http://localhost:8000/auth/register -H "Content-Type: application/json" -d '{"name":"X Y","email":"x@y.edu","password":"secret12","role":"teacher"}'   # 403
# log in as teacher, then check /execution/security-status (200), as student (403)

# Existing live-stack suites
docker compose exec -T backend python -m unittest tests/test_feature_improvements.py -v
docker compose exec -T backend python -m unittest tests/test_security_verification.py -v

# Production config check
docker compose -f docker-compose.prod.yml config -q   # requires SECRET_KEY + GRADER_INTERNAL_TOKEN
```

## 8. Functionality preserved

No endpoints, models, tables or data were removed; new DB columns are nullable and additive. Behaviour changes are limited to the authorization/filtering above, the removal of public teacher sign-up, and teacher-only access to execution status/metrics.
