# CODECLAN — SECURITY AUDIT REPORT

**Audit & Remediation Date:** 2026-12-25  
**Scope:** Authentication, RBAC/IDOR, Input Validation, Web/CORS/CSRF Security, Secrets Management, Dependency Vulnerabilities, Docker & Code Execution Sandbox Isolation, Audit Logging.

---

## 1. SECURITY CONTROL MATRIX (POST-REMEDIATION)

| Control | Status | Verification Evidence |
| --- | --- | --- |
| Password Hashing | **PASS** | `backend/app/auth.py`: PBKDF2-HMAC-SHA256 (`200,000` iterations, 16-byte salt, `hmac.compare_digest`, dummy hash timing equalization). |
| Session / Token Security & Revocation | **PASS** | HMAC-SHA256 signed tokens with `exp`, `tv` (`token_version`) revocation, immediate cutoff on `is_active=False`. |
| Password Reset & Account Invites | **PASS** | Single-use 24-byte random codes stored as SHA-256 digests (`invite_token_hash`) with `INVITE_TTL_HOURS=72`. Verified live via `live_auth_helper.py` teacher invite activation without weakening `/auth/register`. |
| HttpOnly Cookies & CSRF Protection | **PASS** | `codeclan_session` (`HttpOnly`, `SameSite=Lax`, `Secure=true` in prod) + `codeclan_csrf` double-submit token checked via `hmac.compare_digest`. |
| Role-Based Access Control (RBAC) & IDOR | **PASS** | `require_admin`, `require_teacher`, `get_current_user` enforced across all routers (including `/execution/metrics` returning `401` to anonymous callers and `/problems` returning `403` to students). All security tests pass. |
| Secret Management & Production Fail-Closed | **PASS** | `backend/app/secrets_config.py` rejects unset, `<32` char, low-entropy, or placeholder `SECRET_KEY` / `GRADER_INTERNAL_TOKEN`, and requires distinct values. Zero `.env` files or secrets tracked in Git. |
| CORS & Private LAN HTTP Guardrails | **PASS** | `backend/app/web_security.py` forbids `*` wildcards and requires `https://` in production unless `ALLOW_PRIVATE_LAN_HTTP=true` is explicitly opted in for RFC1918/`.lan`/`.local` hosts only. |
| Security HTTP Headers & API Docs Lockout | **PASS** | Strict CSP, `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `COOP: same-origin`, `Cache-Control: no-store`, `HSTS` over HTTPS. `/docs`, `/redoc`, `/openapi.json` disabled by default in prod. |
| Rate Limiting & Brute-Force Protection | **PASS** | Redis-backed sliding windows + lockouts with automatic in-memory fallback verified during live Redis outage. |
| SQL Injection Prevention | **PASS** | SQLAlchemy ORM & parameterized queries; `SQL_ECHO` now safely defaults to `false` in `backend/app/database.py`. |
| Audit Logging | **PASS** | Structured JSON audit logs persisted to `audit_logs` table for auth, admin, CRUD, reports, backups, restore drills, and bootstrap. |
| Docker Socket Isolation (Policy Proxy) | **PASS** | Re-verified live post-remediation (`run_proxy_audit.ps1 -Proxy policy`): **27/27** malicious probes **BLOCKED**, **3/3** legitimate sandbox ops **ALLOWED**, unrelated `audit-victim` untouched. |
| Student Sandbox Isolation (Runtime) | **PARTIAL** | Live sandbox verified: `uid=65534:65534`, RO rootfs, `--network none`, `--ipc none`, `--cap-drop ALL`, `no-new-privileges`, bounded memory/cpus/pids/ulimits, zero host env secrets, zero `/var/run/docker.sock`, zero leftover containers. **gVisor `runsc` kernel isolation is `MANUAL REQUIRED` on Ubuntu Linux.** |
| Production Debug Mode | **PASS** | `EXECUTION_ENV=production`, `SQL_ECHO=false`, no `--reload`, no bind mounts, static Nginx SPA. |
| Dependency Vulnerability Scan | **PASS** (with 1 documented unpatched upstream CVE) | Frontend `npm audit`: **0 vulnerabilities** (`semver 6.3.2`). Backend `pip-audit -r backend/requirements.txt --strict`: 0 fixable vulnerabilities; 1 unpatched upstream CVE (`CVE-2026-137940` in latest `pillow 13.0.0`, no upstream fix released yet — affects `PIL.ImageMath` on crafted mode-`I` TIFFs, which CodeClan never invokes; explicitly ignored in CI until Pillow releases a fix). |

---

## 2. REMEDIATION LOG

1. **FIXED — TLE/OOM Signal Misclassification (`backend/app/grading/sandbox.py`):** Inspected `{{.State.OOMKilled}}` before container removal so CPU-time kills report `Time Limit Exceeded` accurately.
2. **FIXED — Frontend `semver` Moderate ReDoS (`GHSA-rfgr-cjwv-66j6`):** Upgraded `semver` `6.3.1 -> 6.3.2` (`dev: true`, 3-line diff in `frontend/package-lock.json`); `npm audit` reports `0 vulnerabilities`.
3. **FIXED — `SQL_ECHO` Safe Default (`backend/app/database.py`):** Changed default from `"true"` to `"false"` so SQL statements/parameters are never logged unless explicitly enabled.
4. **FIXED — Live Test Auth Hygiene (`backend/tests/live_auth_helper.py`, `backend/tests/test_universal_engine.py`):** Provisioned test teachers via `docker compose exec -T backend python -m scripts.manage_users invite` + `/auth/register` with invite code and authenticated `/execution/metrics` with `teacher_token` — zero weakening of RBAC or registration rules.
5. **MANUAL REQUIRED — gVisor (`runsc`) on Ubuntu Linux:** Must be installed and live-verified on the department Linux host before production use.
