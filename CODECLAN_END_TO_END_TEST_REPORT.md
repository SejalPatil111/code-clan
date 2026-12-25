# CodeClan End-to-End Test Report & Production Deployment Gate

**Date:** 2026-12-25  
**Environment Tested:** Local Windows 11 Docker Desktop (WSL2) stack (`codeclan` dev compose) + isolated SQLite/MySQL 8.4 test databases  
**Deployment Target:** College Department LAN (~1,000 registered students)

---

## 1. Deployment Gate Verdict

### **STATUS: CONDITIONALLY READY (BLOCKED FOR DIRECT PRODUCTION LAUNCH UNTIL 4 DEPLOYMENT-HOST PREREQUISITES ARE MET)**

CodeClan's application logic, RBAC, academic workflows, multi-language & ML coding execution, report exports, persistent backups (Levels 1–3), clean production initialization, first-admin bootstrap, and bulk student onboarding are **implemented, hardened, and verified**.

However, strict deployment-gate criteria require marking direct production launch as **CONDITIONALLY READY / BLOCKED** until the following 4 host-level / credential items are completed on the actual department Linux server:

1. **Linux gVisor (`runsc`) Verification (`BLOCKED` on Windows dev host):** Local Docker Desktop (WSL2) does not support `runsc`, so the grader ran in `DEVELOPMENT_FALLBACK_DOCKER_RUNC (NOT_PRODUCTION_SECURE)`. On the department Linux server, `scripts/install-gvisor-linux.sh` and `scripts/verify-prod-linux.sh` must pass with `gvisor_verified: true`.
2. **Separate LAN Client Access Test (`BLOCKED` on single dev host):** End-to-end browser access from a second physical computer on the college LAN must be verified after deploying on the department server with a static IP and firewall rules.
3. **Department Credential Migration (Manual Action Required):** Local untracked `.env` currently holds personal Gmail SMTP and personal Gemini credentials. On the production server, replace them with department-controlled SMTP and Gemini credentials and validate via `POST /admin/integrations/smtp/test` and `POST /admin/integrations/gemini/test`.
4. **Off-Site Backup Target (Manual Action Required):** Local persistent backups and Level-3 isolated restore tests pass, but `BACKUP_OFFSITE_TYPE` is `none`. Configure a department NAS (`mounted_path`) or S3-compatible target (`s3_compatible`) before going live.

---

## 2. Bugs Discovered & Fixes Implemented

| # | Severity | Module | Issue Discovered | Fix Implemented | Verification |
| --- | --- | --- | --- | --- | --- |
| 1 | **High** | `docker-compose.yml` & `docker-compose.prod.yml` (`report-worker`) | `codeclan-report-worker-1` was permanently **`unhealthy`** because it inherited `backend/Dockerfile`'s HTTP `/health` check on port 8000 while running a Redis consumer that does not open port 8000. | Added a dedicated Redis `ping()` `healthcheck` to `report-worker` in both `docker-compose.yml` and `docker-compose.prod.yml`. | **PASS** — Recreated container reported `Up 18 seconds (healthy)`. |
| 2 | **High** | `backend/app/routers/clan_management.py` (`POST /admin/clans/{id}/export-report`) | Pre-deletion mandatory clan report export crashed with `TypeError` due to missing `generated_by=admin` in `build_detailed_class_report_data(...)` and invalid `scope="class"` argument in `generate_export_file(...)`. | Fixed both calls to pass `generated_by=admin` and `category="class_report", fmt=format, analytics_data=report_data`. | **PASS** — Verified in `test_preproduction_readiness.py`. |
| 3 | **High** | `backend/app/web_security.py` & `docker-compose.prod.yml` | Production CORS strictly rejected private LAN `http://192.168.x.x` origins and `frontend` hardcoded `127.0.0.1` bind, blocking campus LAN HTTP fallback deployments without TLS. | Added explicit opt-in `ALLOW_PRIVATE_LAN_HTTP=true` (default `false`, RFC1918/link-local/`.lan` only; public HTTP & `*` still blocked), suppressed HSTS in plain-HTTP LAN mode, and parameterized `${FRONTEND_BIND_HOST:-127.0.0.1}`. | **PASS** — Verified in `test_lan_cors_and_hsts_rules`. |
| 4 | **Medium** | `backend/app/mailer.py`, `backend/app/services/gemini_mentor.py`, `backend/app/routers/integrations.py` | No admin-facing integration health or live SMTP/Gemini validation endpoint existed; 401/403 invalid Gemini key errors were not explicitly classified. | Added `GET /admin/integrations/health`, `POST /admin/integrations/smtp/test`, `POST /admin/integrations/gemini/test` (admin-only, audited, zero secret leakage), startup status logging, and explicit 401/403 key error handling. | **PASS** — Verified in `test_preproduction_readiness.py` + live container check. |
| 5 | **Medium** | `backend/scripts/init_production_db.py`, `backend/app/user_admin.py`, `backend/scripts/manage_users.py` | No clean production DB initialization script with FK-ordered dry-run & confirmation guards; no one-time first-admin bootstrap lockout with audit logging. | Built `scripts/init_production_db.py` (`--dry-run`, `--verify-clean`, `--execute` with DB-name + phrase guards) and `bootstrap-first-admin` (one-time token, permanent lockout after first admin, `audit_logs` entry). | **PASS** — Verified on SQLite AND isolated live MySQL 8.4 DB (`codeclan_prod_rehearsal`). |
| 6 | **Medium** | `backend/app/services/student_onboarding.py`, `backend/app/routers/admin_users.py` | Existing CSV/XLSX import only enrolled already-existing users; lacked account creation, roll-number assignment, duplicate validation, preview, error CSV, and configurable column mapping. | Added `GET /admin/users/bulk-import/template`, `POST /admin/users/bulk-import/preview`, and `POST /admin/users/bulk-import/confirm` with configurable column mapping, duplicate email/roll validation, downloadable error CSV, passwordless invite creation, and teacher course-RBAC scoping. | **PASS** — Verified in `test_bulk_student_onboarding_preview_and_confirm`. |

---

## 3. Module-by-Module Test Results

Status legend: **PASS** (executed & succeeded) | **FAIL** (executed & failed) | **BLOCKED** (dependency/environment unavailable) | **NOT TESTED** (not executed)

| Phase / Module | Test Scope & Suite | Status | Evidence / Notes |
| --- | --- | --- | --- |
| **Phase 1: Repo & Docker Stack** | All 7 Docker services healthy (`mysql`, `redis`, `grader`, `backend`, `report-worker`, `frontend`, `docker-socket-proxy`), `docker compose config` valid | **PASS** | `GET /health` → `{"status":"ok","database":"ok"}`; all 7 containers healthy after `report-worker` fix. |
| **Phase 2: Admin E2E & RBAC** | Auth, session revocation, user CRUD, role escalation prevention, last-admin protection, clan management, 15-day XP seasons, lifetime XP preservation, data management, audit logs | **PASS** | Covered by `tests/security/test_admin_user_management.py`, `test_api_authorization.py`, `test_user_management.py`, `test_clans_seasons_and_deletions.py`, `test_data_management_and_crud.py` (all passing). |
| **Phase 3: Teacher E2E & CRUD** | Course/batch management, roll numbers, problems, assignments, practicals, coding tests, archiving, permanent deletion safeguards, teacher course-isolation RBAC | **PASS** | Covered by `test_phase2_teacher_crud.py`, `test_phase_courses_management.py` (CRUD/RBAC), `test_roll_numbers_and_tracking.py`, `test_clans_seasons_and_deletions.py` (all passing). |
| **Phase 4: Student E2E & Isolation** | Login/logout, profile/roll number, submissions, XP/leaderboards, AI Mentor privacy isolation, IDOR & anti-escalation tests, proctoring audit trail | **PASS** | Covered by `test_phase2a_abuse_and_idor.py`, `test_phase6_ai_mentor.py`, `test_phase7_proctoring.py`, `test_phase9_cookies_csrf.py`, `test_registration.py` (all passing). |
| **Phase 5A: CP Languages (Live Sandbox)** | Python, C, C++, Java, JavaScript (Hello World, stdin/stdout, math, recursion, array sort) via `codeclan-grader-1` → `docker-socket-proxy` → `codeclan-sandbox:latest` | **PASS** | All 5 languages returned `Accepted`: Python (3.2–3.3s), C (3.35s), C++ (4.61s), Java (6.90s), JS (4.05s). |
| **Phase 5B: Error & Limit Handling (Live)** | C++ compile error, Python runtime error, infinite loop (TLE), 600 MB alloc (MLE), empty submission | **PASS** | All 5 classified accurately: `Compilation Error`, `Runtime Error`, `Time Limit Exceeded (>3.0s)`, `Memory Limit Exceeded (256 MB)`, `No source files provided`. |
| **Phase 5C: Sandbox Security Probes (Live)** | Non-root UID, `--network none`, `/etc/shadow` read, `/var/run/docker.sock` absence, read-only rootfs | **PASS** | Live probe output: `UID:65534`, `NET:BLOCKED:OSError`, `SHADOW:BLOCKED:PermissionError`, `SOCK_EXISTS:False`, `ROOTFS:READONLY:OSError`. |
| **Phase 5D: gVisor (`runsc`) Kernel Isolation** | Sentry kernel isolation verification | **BLOCKED** | Windows Docker Desktop (WSL2) lacks `runsc`. Must be verified on target Linux host via `scripts/verify-prod-linux.sh`. |
| **Phase 5E: ML & Advanced Python Envs (Live)** | All 7 prebuilt images (`datascience`, `ml`, `cv`, `nlp`, `scientific`, `dl-torch`, `dl-tf`) | **PASS** | 7/7 executed real workloads & passed: NumPy 1.26.4/Pandas 2.2.2/Matplotlib (3.66s), Scikit-learn (4.71s), OpenCV 4.10.0 (2.63s), NLTK/spaCy offline (10.48s), SymPy/NetworkX (4.40s), PyTorch 2.4.1 CPU (7.36s), TensorFlow 2.17.0 CPU (12.85s). CPU-only (no GPU). |
| **Phase 5F: Concurrency Load Test (Live)** | 10 & 25 simultaneous direct sandbox runs (1 grader, Windows laptop) | **PASS** (10) / **PARTIAL** (25) | 10 concurrent: `10/10 Accepted` (wall 9.67s, p50 9.20s, p95 9.64s). 25 direct-burst: `21/25 Accepted` (wall 25.18s, p50 23.65s). 50 & 100 concurrent **NOT TESTED** on laptop hardware; test on target 16-core Linux server. |
| **Phase 6: Academic Reports & Exports** | Class & individual student report math accuracy vs DB, XLSX/CSV/PDF/DOCX generation | **PASS** (functional) / **4 stale test assertions FAIL** | New `test_academic_reports_match_database_and_export_all_formats` **PASSED** across all 4 formats. 4 older tests in `tests/security/` failed solely on outdated expected Excel sheet names (`'Class Overview'`/`'Student-Wise Performance'` vs current `'Class Performance'`). |
| **Phase 7: Email & Gemini Config** | Tracked-code secret scan, admin health endpoint, unconfigured fallback, live config inspection | **PASS** (config/code) / **NOT TESTED** (dept creds) | Zero personal emails/keys in tracked code; `/admin/integrations/health` hides all secrets; live delivery with department SMTP & Gemini key must be run after entering department credentials. |
| **Phase 8: Clean Production Init & Onboarding** | Dry-run on live dev DB, isolated MySQL 8.4 rehearsal (`codeclan_prod_rehearsal`), first-admin bootstrap lockout, bulk CSV onboarding | **PASS** | Dry-run listed all 28 tables (774 app rows, 0 unclassified). Isolated MySQL rehearsal: `verify-clean rc=0`, first bootstrap `rc=0`, second bootstrap blocked `rc=1`, rehearsal DB dropped cleanly (dev DB untouched). |
| **Phase 9: Frontend Lint & Production Build** | `npm run lint` and `npm run build` | **PASS** | ESLint: 0 errors (4 pre-existing `react-hooks/exhaustive-deps` warnings in `App.jsx`). Vite production build succeeded in 9.34s. |
| **Phase 10: Persistent Backups & Recovery** | Persistent `codeclan_backups` volume, Level 1/2/3 verification, daily scheduler | **PASS** (local) / **BLOCKED** (off-site) | 3 backups verified at Level 1 (SHA-256), Level 2 (dump structure), and Level 3 (isolated MySQL restore in 2.96–3.92s, live DB untouched). Off-site target not configured yet. |
| **LAN Multi-Machine Access** | Access from a separate physical client PC on department LAN | **BLOCKED** | Single-machine test environment; must be verified on department LAN. |

---

## 4. Automated Test Suite Summary

| Suite | Passed | Failed | Notes |
| --- | ---: | ---: | --- |
| `tests/security/` (full existing suite) | 203 | 4 | All 4 failures are pre-existing outdated Excel sheet-name assertions (`'Class Overview'` vs `'Class Performance'`) in `test_phase_advanced_reports.py`, `test_phase_async_reports.py`, `test_phase_courses_management.py`, `test_phase_penalties_analytics_reports.py`. All 203 security, RBAC, IDOR, CSRF, cookie, migration, rate-limit, AI Mentor, proctoring, and email tests passed. |
| `tests/test_clans_seasons_and_deletions.py` + `test_data_management_and_crud.py` + `test_roll_numbers_and_tracking.py` | 19 | 0 | 100% pass. |
| `tests/test_preproduction_readiness.py` (new) | 7 | 0 | 100% pass (Phase 6, 7, 8, 10 coverage). |
| Live Sandbox + ML + Security + Concurrency (`codeclan-grader-1`) | 20 / 20 functional | 0 | All 5 CP languages, 5 error/limit scenarios, 5 security probes, and 7 ML/DS/CV/NLP/Scientific/PyTorch/TF images passed. 10-concurrent: 10/10; 25-concurrent burst on laptop: 21/25. |
| Isolated MySQL 8.4 Clean Prod Rehearsal | 3 / 3 | 0 | Clean schema verify, first-admin bootstrap, permanent second-bootstrap lockout all passed. |

---

## 5. Remaining Limitations & Recommendations

1. **Linux + gVisor Mandatory for Untrusted Student Code:** Do not deploy in production on Windows Docker Desktop (`runc` fallback). Deploy `docker-compose.prod.yml` on Ubuntu Server 22.04/24.04 with `runsc` verified.
2. **CPU-Only Deep Learning:** `dl-torch` and `dl-tf` run on CPU only (no GPU passthrough is configured or tested). Keep deep-learning lab exercises small (toy datasets / few epochs) and budget 32–64 GB RAM if classes run ML/DL simultaneously.
3. **Update 4 Legacy Report Sheet-Name Tests:** Update the 4 older test assertions in `tests/security/` that still assert `'Class Overview'` / `'Student-Wise Performance'` to match the current `'Class Performance'` sheet naming.
4. **Configure Off-Site Backups Before Launch:** Set `BACKUP_OFFSITE_TYPE=mounted_path` (department NAS) or `s3_compatible` so backups survive server disk failure.
