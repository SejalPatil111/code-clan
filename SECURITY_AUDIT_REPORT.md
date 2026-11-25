# CODECLAN — COMPREHENSIVE SECURITY AUDIT & IMPLEMENTATION REVIEW

**Audit Date:** 2026-11-19  
**Target System:** CodeClan (AIDS Department Workspace — Coding Practice, Learning, and Assessment Platform)  
**Repository Commit Audited:** `b2650eb` (`main`)  
**Audit Methodology:** Source-code-level manual review (FastAPI backend, Grader Worker, Docker Socket Policy Proxy, Sandbox Runner, Evaluators, SQLAlchemy schema, React/Vite frontend), Docker Compose & container runtime verification, and static analysis (`bandit`).  
**Constraint Verification:** **Zero application files were modified during this audit.** All secrets, database passwords, and signing keys observed in configuration files have been redacted as `<REDACTED>`.

---

## Table of Contents

1. [Section A — Executive Summary](#section-a--executive-summary)
2. [Section B — Architecture Overview & Trust Boundaries](#section-b--architecture-overview--trust-boundaries)
3. [Section C — Security Scorecard (0–10)](#section-c--security-scorecard-010)
4. [Section D — Detailed Vulnerability Findings (`SEC-001` to `SEC-015`)](#section-d--detailed-vulnerability-findings-sec-001-to-sec-015)
5. [Phase 1 — Project Structure, Stack Discrepancies & Architecture Review](#phase-1--project-structure-stack-discrepancies--architecture-review)
6. [Phase 2 — Authentication & Authorization Audit](#phase-2--authentication--authorization-audit)
7. [Phase 3 — API Security Audit (Complete 36-Endpoint Inventory)](#phase-3--api-security-audit-complete-36-endpoint-inventory)
8. [Phase 4 — Code Execution Sandbox & Docker Socket Policy Proxy Audit](#phase-4--code-execution-sandbox--docker-socket-policy-proxy-audit)
9. [Phase 5 — Universal Execution Engine Audit (All 8 Environments)](#phase-5--universal-execution-engine-audit-all-8-environments)
10. [Phase 6 — Grader Worker Security & Reliability Audit](#phase-6--grader-worker-security--reliability-audit)
11. [Phase 7 — Hidden Test Case & Evaluator Security Audit](#phase-7--hidden-test-case--evaluator-security-audit)
12. [Phase 8 — Database Security Audit](#phase-8--database-security-audit)
13. [Phase 9 — File Upload & Archive Extraction Security Audit](#phase-9--file-upload--archive-extraction-security-audit)
14. [Phase 10 — Frontend Security Audit](#phase-10--frontend-security-audit)
15. [Phase 11 — Rate Limiting & Abuse Prevention Audit](#phase-11--rate-limiting--abuse-prevention-audit)
16. [Phase 12 — Competition, Timed Test & Assessment Integrity Audit](#phase-12--competition-timed-test--assessment-integrity-audit)
17. [Phase 13 — Logging, Monitoring & Error Handling Audit](#phase-13--logging-monitoring--error-handling-audit)
18. [Phase 14 — Configuration & Deployment Security Audit](#phase-14--configuration--deployment-security-audit)
19. [Phase 15 — Dependency & Supply Chain Security Audit](#phase-15--dependency--supply-chain-security-audit)
20. [Phase 16 — Existing Tests & Non-Destructive Security Testing Plan](#phase-16--existing-tests--non-destructive-security-testing-plan)
21. [Phase 17 — Previously Discussed Features & Implementation Gaps](#phase-17--previously-discussed-features--implementation-gaps)
22. [Phase 18 — OWASP Top 10 & Online Judge Domain Security Review](#phase-18--owasp-top-10--online-judge-domain-security-review)
23. [Prioritized Remediation Roadmap (P0–P3)](#prioritized-remediation-roadmap-p0p3)
24. [Final Recommendations — Direct Answers to All 22 Audit Questions](#final-recommendations--direct-answers-to-all-22-audit-questions)

---

## Section A — Executive Summary

### 1. Overall Security Posture
CodeClan exhibits **exceptionally strong container sandboxing and Docker daemon isolation** for an academic final-year engineering project, paired with **significant gaps in API-layer authentication, role-based access control (RBAC), rate limiting, and server-side timed assessment enforcement**.

Specifically:
- **Where CodeClan excels (Execution Infrastructure):**
  - The **Docker Socket Policy Proxy** (`backend/policy_proxy/policy.py` and `proxy.py`) is a genuine, defense-in-depth security boundary. It parses and re-serializes every `POST /containers/create` payload, prevents Go `encoding/json` case-collision attacks, blocks bind mounts, host networking, capabilities, privileged mode, and non-`65534:65534` UIDs, and tracks container ownership so the grader worker cannot inspect, exec into, or delete infrastructure containers.
  - **Two-stage runtime verification** (`backend/app/grading/sandbox.py`) inspects every created container before `docker start` and enforces fail-closed behavior (`BLOCKED_UNSAFE_RUNTIME_GVISOR_REQUIRED`) when `EXECUTION_ENV=production` or `SANDBOX_REQUIRE_GVISOR=true`.
  - **Hidden test cases and hidden datasets** are strictly stripped from student problem payloads (`_build_public_problem_response`), excluded at the SQL query level from `POST /submissions/run-samples`, and redacted to pass/fail counts in student submission responses (`_submission_to_response`).
  - **Custom teacher evaluator scripts (`custom_script`)** execute in a separate, unprivileged, network-isolated container (`codeclan-evl-*`) rather than inside the grader worker process or inside the student container.
- **Where CodeClan is vulnerable (API & Application Layer):**
  - **10 read endpoints in `backend/main.py` lack `Depends(get_current_user)` altogether**, leaking all students' PII (full names, emails, enrollment statuses, scores, and XP) via `GET /assignments`, `GET /coding-tests`, and `GET /leaderboard`, and exposing internal runtime/kernel metadata via `GET /execution/security-status` (`SEC-001`).
  - **Broken Object/Function Level Authorization on `GET /users` and `GET /users/{id}`** allows any authenticated student to dump the entire user directory, including teacher and admin email addresses (`SEC-002`).
  - **Hardcoded fallback `SECRET_KEY`** (`"code-clan-dev-secret-change-me"`) in `backend/app/auth.py` and `backend/app/grading/worker.py`, combined with placeholder values in `.env` and a missing `SECRET_KEY` in `backend/.env`, allows offline forgery of teacher/admin bearer tokens and internal grader RPC tokens if deployed without overriding `.env` (`SEC-003`).
  - **No server-side timer or time-window enforcement on `POST /submissions` for `coding_test` submissions** (`SEC-005`). The countdown timer in `CodingWorkspace.jsx` is enforced only in the browser; a student can submit solutions before `start_time`, after `end_time`, after their personal `duration` expires, or even after calling `POST /coding-tests/{id}/complete`.
  - **Rate limiting is only implemented on `POST /submissions/run-samples`**, leaving `POST /auth/login` (brute-force), `POST /auth/register` (account spam), and `POST /submissions` (grader queue DoS) completely unprotected (`SEC-006`).

### 2. Deployment Suitability Assessment

| Deployment Environment | Current Suitability | Verdict & Rationale |
| :--- | :--- | :--- |
| **Local Academic Demo / Viva Presentation** | **Ready / Safe** | Strong sandbox isolation, decoupled grader worker, and hidden-test protection make it completely safe for live classroom/viva demonstrations on a local machine. |
| **Department LAN / Private College Server** | **Conditionally Ready (Fix P0 & P1 First)** | On a campus network where curious students have network access to port `8000`, students can trivially query unauthenticated `/assignments`, `/users`, and `/coding-tests` endpoints (`SEC-001`, `SEC-002`), bypass coding test timers (`SEC-005`), or flood the grader queue (`SEC-006`). Fixing P0/P1 items takes ~1–2 days and makes it LAN-ready. |
| **Public Internet Deployment** | **NOT Ready Until P0, P1 & P2 Are Fixed** | Requires mandatory non-default `SECRET_KEY` enforcement at startup, authentication on all sensitive endpoints, login/submission rate limiting, a real Linux host with `runsc` (gVisor) installed, and replacing the Vite dev server in `frontend/Dockerfile` with a production Nginx/TLS reverse proxy. |

### 3. Top 5 Most Urgent Actions
1. **Enforce non-default `SECRET_KEY` and separate `INTERNAL_RPC_TOKEN` at startup** (`SEC-003`).
2. **Add authentication and role/ownership filtering to `GET /assignments`, `GET /coding-tests`, `GET /users`, `GET /problems`, `GET /leaderboard`, `GET /execution/security-status`, and `GET /execution/metrics`** (`SEC-001`, `SEC-002`).
3. **Enforce server-side coding test start/end windows, per-student duration timers, an explicit `POST /coding-tests/{id}/start` endpoint, and post-completion locks on `POST /submissions`** (`SEC-005`).
4. **Add rate limiting to `POST /auth/login`, `POST /auth/register`, and `POST /submissions`** (`SEC-006`).
5. **Enforce payload size caps (`max_length`) and validation on student academic practical attachments (`attachment_content_b64`)** (`SEC-007`).

---

## Section B — Architecture Overview & Trust Boundaries

### 1. Actual Verified Architecture Diagram

```
+-----------------------------------------------------------------------------------+
|                        UNTRUSTED CLIENT TIER (Browser)                            |
|  React 19 + Vite + Monaco Editor (Port 5173)                                      |
|  - Holds Bearer Token in localStorage ("codeclan_token")                          |
|  - Enforces UI-only timer & anti-paste warning (NOT a security boundary)          |
+-----------------------------------------------------------------------------------+
                                         |
                                         | HTTP REST (JSON, Authorization: Bearer)
                                         v
+-----------------------------------------------------------------------------------+
|                   APPLICATION API TIER (codeclan_app_net)                         |
|  FastAPI Backend (`backend/main.py`, Port 8000, UID 10001 `appuser` in image)     |
|  - Authenticates PBKDF2-SHA256 passwords & HMAC-SHA256 tokens (`app/auth.py`)     |
|  - Filters hidden test cases & hidden datasets (`_build_public_problem_response`) |
|  - Enqueues graded jobs (`Submission.status = "queued"`) in MySQL                 |
|  - Forwards sample runs via HTTP POST + `X-Internal-Token` to Grader Worker       |
|  - HAS NO DOCKER CLI AND NO ACCESS TO `/var/run/docker.sock`                      |
+-----------------------------------------------------------------------------------+
             |                                                   |
             | SQLAlchemy (TCP 3306)                             | HTTP (TCP 8090)
             | `codeclan_app_net`                                | `X-Internal-Token`
             v                                                   v
+-------------------------------------+   +-----------------------------------------+
|       DATA TIER (MySQL 8.0)         |   |      EXECUTION ORCHESTRATION TIER       |
|  `codeclan-mysql-1` (Port 3306)     |<--|  Grader Worker (`app/grading/worker.py`)|
|  - Stores Users, Problems, Hidden   |   |  - Joins `codeclan_app_net` AND         |
|    TestCases, Datasets (LONGBLOB),  |   |    internal `codeclan_control_net`      |
|    Submissions, ExecutionMetrics    |   |  - Claims jobs via `FOR UPDATE`         |
|  - No network route to sandbox      |   |    `SKIP LOCKED`                        |
+-------------------------------------+   |  - Sets `DOCKER_HOST=tcp://proxy:2375`  |
                                          |  - HAS NO DIRECT `/var/run/docker.sock` |
                                          +-----------------------------------------+
                                                                 |
                                                                 | HTTP Docker API (TCP 2375)
                                                                 | `codeclan_control_net` (internal: true)
                                                                 v
                                          +-----------------------------------------+
                                          |     DOCKER SOCKET POLICY PROXY TIER     |
                                          |  `policy_proxy/proxy.py` + `policy.py`  |
                                          |  - SOLE holder of `/var/run/docker.sock`|
                                          |  - Allowlists endpoints & images        |
                                          |  - Strips/rejects mounts, networking,   |
                                          |    capabilities, privileged mode        |
                                          |  - Tracks `owned_ids` (`codeclan-sbx-*`,|
                                          |    `codeclan-evl-*`)                    |
                                          +-----------------------------------------+
                                                                 |
                                                                 | Unix Socket (`/var/run/docker.sock`)
                                                                 v
+-----------------------------------------------------------------------------------+
|                     EPHEMERAL ISOLATED SANDBOX TIER (Docker Engine)               |
|  Student Container (`codeclan-sbx-<uuid>`) & Evaluator (`codeclan-evl-<uuid>`)    |
|  - `--network none`, `--ipc none`, `--read-only`, `--cap-drop ALL`                |
|  - `--security-opt no-new-privileges`, `--user 65534:65534` (`nobody:nogroup`)    |
|  - `--pids-limit 64..192`, `--memory 256m..1536m`, `--tmpfs /tmp:rw,noexec,nosuid`|
|  - Runtime: `runsc` (gVisor) when available; `runc` fallback only in development  |
|  - Data I/O solely via streamed TAR over stdin/stdout (`/usr/local/bin/sandbox-runner`)|
+-----------------------------------------------------------------------------------+
```

### 2. Trust Boundaries Identified
1. **Trust Boundary 1 (Browser ↔ FastAPI Backend):** Untrusted HTTP input from students, teachers, and unauthenticated clients. Every request parameter, token, role claim, and timer constraint must be validated server-side.
2. **Trust Boundary 2 (FastAPI Backend ↔ Grader Worker):** Internal RPC boundary over `codeclan_app_net` (`http://grader:8090/internal/*`), authenticated via the `X-Internal-Token` HTTP header.
3. **Trust Boundary 3 (Grader Worker ↔ Docker Socket Policy Proxy):** Privilege boundary over `codeclan_control_net` (`internal: true`). Even if the Grader Worker process is compromised, it cannot mount the host filesystem or escape via the Docker socket because `policy_proxy` validates and re-serializes all Docker Engine API calls.
4. **Trust Boundary 4 (Docker Daemon / Host Kernel ↔ Ephemeral Sandbox Containers):** Untrusted student code and custom teacher evaluation scripts execute inside `codeclan-sbx-*` and `codeclan-evl-*` as UID `65534:65534` with zero network interfaces, read-only rootfs, dropped capabilities, and optional gVisor (`runsc`) syscall interception.

---

## Section C — Security Scorecard (0–10)

| # | Security Category | Score (0–10) | Assessment Summary |
| :-: | :--- | :-: | :--- |
| 1 | **Authentication** | **6.0 / 10** | Strong PBKDF2-HMAC-SHA256 (`210,000` iterations, 16-byte random salt, `hmac.compare_digest`), but penalized for weak default `SECRET_KEY` fallback (`SEC-003`), stateless non-revocable tokens (`SEC-009`), weak 6-char password minimum (`SEC-013`), and pre-seeded account claim without email verification. |
| 2 | **Authorization (RBAC & IDOR)** | **4.5 / 10** | Teacher write endpoints and `/submissions` properly check roles/ownership, **but** 10 read endpoints lack `Depends(get_current_user)` (`SEC-001`), `/assignments` and `/coding-tests` leak all students' PII/status without auth, and `/users` allows any student to dump all users (`SEC-002`). |
| 3 | **API Security** | **6.0 / 10** | Pydantic schemas validate most payloads and file sizes, but practical attachments (`attachment_content_b64`) have no size limit (`SEC-007`), and coding test submissions lack server-side time-window and duration validation (`SEC-005`). |
| 4 | **Database Security** | **7.5 / 10** | 100% SQLAlchemy ORM parameterized queries (zero SQL injection), internal-only MySQL in `docker-compose.prod.yml`, and `FOR UPDATE SKIP LOCKED` job claiming; penalized for missing SQL `UniqueConstraint` on enrollment join tables (`SEC-012`) and `.env` credential hygiene. |
| 5 | **Docker Sandbox** | **9.0 / 10** | Comprehensive defence-in-depth flags (`--network none`, `--ipc none`, `--read-only`, `--cap-drop ALL`, `no-new-privileges`, `--user 65534:65534`, `--memory-swap == --memory`, `--pids-limit`, `noexec` `/tmp`, `prlimit` RLIMITs, post-create `docker inspect` verification). Minor deduction for shared UID `65534` between supervisor and child in `run_project` (`SEC-010`). |
| 6 | **Host Isolation** | **9.0 / 10** | Backend has no Docker CLI or socket; Grader talks only to `policy_proxy`; `policy_proxy` blocks all bind mounts, volumes, devices, host namespaces, and case-collision JSON keys; fail-closed gVisor check in production mode. |
| 7 | **Network Isolation** | **9.5 / 10** | Every sandbox and evaluator container is forced to `NetworkMode: "none"` by both `sandbox.py` and `policy_proxy/policy.py`, and verified via `docker inspect` before `docker start`. `codeclan_control_net` is marked `internal: true`. |
| 8 | **Grader Worker** | **8.5 / 10** | Dedicated service, atomic job claiming (`FOR UPDATE SKIP LOCKED`), stale lease reaper (`LEASE_TIMEOUT_SECONDS=180`), orphan container cleanup, bounded thread pools, and internal token auth. Deducted slightly because `INTERNAL_TOKEN` shares `SECRET_KEY` (`SEC-003`). |
| 9 | **File Upload Security** | **7.0 / 10** | Multi-file submissions and datasets enforce strict POSIX path normalization, `..` rejection, byte/file count caps, and safe tar extraction (`_safe_extract` rejects symlinks/hardlinks/devices/FIFOs). Penalized for unbounded `attachment_content_b64` in academic practicals (`SEC-007`). |
| 10 | **Hidden Test Security** | **9.5 / 10** | Hidden test cases, hidden datasets, and `custom_evaluator_script` are stripped from public problem APIs, never loaded during `/submissions/run-samples`, and redacted to pass/fail summaries in student submission responses. |
| 11 | **Frontend Security** | **7.0 / 10** | React automatic JSX escaping prevents XSS (zero `dangerouslySetInnerHTML`, `eval`, or `innerHTML` across `frontend/src`), and teacher views are gated by role. Penalized for `localStorage` token persistence (`SEC-009`) and relying on client-side coding test timers (`SEC-005`). |
| 12 | **Rate Limiting** | **3.5 / 10** | Only `POST /submissions/run-samples` has a rate limit (15 req/min in-memory). `POST /auth/login`, `POST /auth/register`, and `POST /submissions` have zero rate limiting (`SEC-006`). |
| 13 | **Logging & Error Handling** | **7.0 / 10** | Structured grader logs, `ExecutionMetrics` table telemetry, and automatic stderr path sanitization (`_sanitize_stderr`). Minor exception string reflection in `/execution/security-status` and `/internal/run-samples` (`SEC-014`). |
| 14 | **Deployment Security** | **6.5 / 10** | `docker-compose.prod.yml` adds `read_only: true`, `cap_drop: [ALL]`, and `no-new-privileges` to backend/grader/proxy and removes MySQL host port bindings, **but** `docker-compose.yml` bind-mounts `./backend:/app` read-write and `frontend/Dockerfile` runs `npm run dev` instead of a production static server (`SEC-011`). |
| 15 | **Dependency Security** | **8.0 / 10** | Lean dependency tree; all 8 execution environment `requirements-*.txt` files pin exact `==` versions for supply-chain reproducibility. Minor improvements needed for pinning `backend/requirements.txt` exact versions and removing unused frontend libraries. |
| **OVERALL** | **Weighted Platform Score** | **7.2 / 10** | **Strong container/execution security architecture; urgent fixes needed in API auth/RBAC, rate limiting, and server-side test timer enforcement.** |

---

## Section D — Detailed Vulnerability Findings (`SEC-001` to `SEC-015`)

---

### `SEC-001` — Unauthenticated Access & Student PII / Progress Leakage on Multiple Read Endpoints
- **Severity:** **High**
- **Status:** **Confirmed Vulnerability**
- **Affected Components:**
  - `backend/main.py:781-812` (`GET /problems`, `GET /problems/{problem_id}`)
  - `backend/main.py:1830-1884` (`GET /assignments`, `GET /assignments/{assignment_id}`)
  - `backend/main.py:2491-2532` (`GET /coding-tests`, `GET /coding-tests/{test_id}`)
  - `backend/main.py:2720-2753` (`GET /leaderboard`)
  - `backend/main.py:281-368` (`GET /execution/security-status`, `GET /execution/metrics`)
  - `backend/main.py:270-278` (`GET /environments`)
- **Evidence:**
  - None of the 10 endpoints listed above include `current_user: User = Depends(get_current_user)` in their FastAPI function signature.
  - In `backend/main.py:1830-1884`, `GET /assignments` and `GET /assignments/{assignment_id}` call `_build_assignment_response(a)` (`lines 1712-1776`), which populates `students: List[AssignedStudentInfo]` containing `student_id`, `name`, `email`, `status`, and `submitted_at` for **every student assigned to the assignment** (`lines 1733-1749`).
  - In `backend/main.py:2491-2532`, `GET /coding-tests` and `GET /coding-tests/{test_id}` accept an arbitrary query parameter `student_id: Optional[int] = None` without authentication and call `_build_coding_test_response(t, student_id=student_id)`, revealing any target student's test status (`my_status`), score (`my_score`), XP (`xp_awarded`), and the full list of test problems (`problem_ids` and problem titles) even before a test starts.
  - In `backend/main.py:2720-2753`, `GET /leaderboard` returns every student's `id`, `name`, `email`, `xp`, `problems_solved`, and `tests_completed` without authentication.
  - In `backend/main.py:281-368`, `GET /execution/security-status` and `GET /execution/metrics` expose host/sandbox kernel version strings (`host_kernel`, `sandbox_kernel`), runtime mode (`runc` vs `runsc`), active container counts, and queue telemetry without authentication.
- **Risk:**
  - Unauthenticated scraping of all students' personal data (names, college email addresses, academic grades, test scores, assignment completion statuses).
  - Pre-test leakage of coding test problem sets before a student begins a timed examination.
  - Infrastructure reconnaissance via `/execution/security-status`.
- **Attack Scenario:**
  1. An unauthenticated attacker (or any student on the network) runs `curl http://<server>:8000/assignments` and `curl http://<server>:8000/leaderboard`.
  2. The server responds with full JSON objects listing every student's `id`, `name`, `email`, assignment submission timestamps, and leaderboard stats.
  3. The attacker runs `curl "http://<server>:8000/coding-tests?student_id=12"` to inspect student `12`'s examination scores and problem IDs, then fetches each problem statement via `curl http://<server>:8000/problems/<id>` before starting the timed exam.
- **Recommended Fix:**
  1. Add `current_user: User = Depends(get_current_user)` to `GET /problems`, `GET /problems/{problem_id}`, `GET /assignments`, `GET /assignments/{assignment_id}`, `GET /coding-tests`, `GET /coding-tests/{test_id}`, and `GET /leaderboard`.
  2. Add `_teacher: User = Depends(require_teacher)` to `GET /execution/security-status` and `GET /execution/metrics` (or redact kernel/internal details for non-teachers).
  3. In `GET /assignments` and `GET /assignments/{assignment_id}`, if `current_user.role == "student"`, force filtering to `current_user.id` and redact the full `students` roster list so a student only sees their own assignment status (`my_status`, `my_submitted_at`).
  4. In `GET /coding-tests` and `GET /coding-tests/{test_id}`, if `current_user.role == "student"`, ignore any user-supplied `student_id` query parameter (force `student_id = current_user.id`) and hide `problems`/`problem_ids` until the coding test is active and the student has started it.
- **Verification:**
  - Verify that unauthenticated `GET` requests to all 9 protected endpoints return `401 Not authenticated`.
  - Verify that a student token calling `GET /assignments` or `GET /coding-tests?student_id=<other_id>` only receives their own status and zero peer email addresses.

---

### `SEC-002` — Broken Function-Level Authorization on User Directory (`GET /users` and `GET /users/{user_id}`)
- **Severity:** **High**
- **Status:** **Confirmed Vulnerability**
- **Affected Components:**
  - `backend/main.py:457-480` (`list_users`, `get_user`)
- **Evidence:**
  ```python
  @app.get("/users", response_model=List[UserResponse], tags=["Users"])
  def list_users(
      role: Optional[str] = Query(None, description="Filter by role: student, teacher, admin"),
      skip: int = 0,
      limit: int = 100,
      db: Session = Depends(get_db),
      _current_user: User = Depends(get_current_user),
  ):
  ```
  Both `GET /users` and `GET /users/{user_id}` require only `Depends(get_current_user)` rather than `Depends(require_teacher)` or a self-check (`_current_user.id == user_id`).
- **Risk:**
  - Horizontal and vertical user enumeration: any logged-in student can list all student, teacher, and admin accounts, including their `id`, `name`, `email`, `role`, and `created_at`.
  - Combined with `SEC-013` (setting a password on any pre-seeded user account that has `password_hash = NULL`), enumerating `/users` helps an attacker identify accounts to target.
- **Attack Scenario:**
  1. A student logs in and sends `GET /users?role=teacher` with their student Bearer token.
  2. The API returns the full list of teacher accounts and email addresses.
- **Recommended Fix:**
  - Restrict `GET /users` to `_teacher: User = Depends(require_teacher)`.
  - In `GET /users/{user_id}`, require `_current_user.role in ("teacher", "admin") or _current_user.id == user_id`, raising `HTTPException(status_code=403)` otherwise.
- **Verification:**
  - Test `GET /users` with a student Bearer token and confirm `403 Teacher or admin role required`.

---

### `SEC-003` — Weak Default `SECRET_KEY` Fallback in Source Code & `.env`, Shared With Internal Grader RPC
- **Severity:** **High**
- **Status:** **Confirmed Vulnerability**
- **Affected Components:**
  - `backend/app/auth.py:28` (`SECRET_KEY = os.getenv("SECRET_KEY", "code-clan-dev-secret-change-me")`)
  - `backend/app/grading/worker.py:96` (`INTERNAL_TOKEN = os.getenv("SECRET_KEY", "code-clan-dev-secret-change-me")`)
  - `backend/main.py:201` (`GRADER_INTERNAL_TOKEN = os.getenv("SECRET_KEY", "code-clan-dev-secret-change-me")`)
  - `.env:33` (`SECRET_KEY=change-me-to-a-long-random-string`)
  - `backend/.env` (does not define `SECRET_KEY` at all)
- **Evidence:**
  - `backend/app/auth.py:28` falls back to the well-known literal `"code-clan-dev-secret-change-me"` whenever `SECRET_KEY` is unset (such as when running `uvicorn main:app` locally using `backend/.env`).
  - Even under Docker Compose, `.env:33` contains the static template string `change-me-to-a-long-random-string`.
  - Because `create_access_token` (`backend/app/auth.py:68-76`) signs `{"sub": user_id, "role": role, "exp": exp}` using HMAC-SHA256 with `SECRET_KEY`, and `get_current_user` (`backend/app/auth.py:111`) looks up `User.id == payload.get("sub")`, anyone who knows the default `SECRET_KEY` can forge a valid Bearer token for `sub=1` (or any teacher user ID found via `SEC-002`) and gain full Teacher/Admin privileges.
  - Furthermore, the exact same `SECRET_KEY` is reused as `X-Internal-Token` between the FastAPI backend and the Grader Worker (`backend/app/grading/worker.py:96`).
- **Risk:**
  - Complete authentication bypass and privilege escalation to Teacher/Admin if deployed with default or template `.env` values.
- **Attack Scenario:**
  1. An attacker computes `create_access_token(user_id=<teacher_id>, role="teacher")` offline using `"code-clan-dev-secret-change-me"` or `"change-me-to-a-long-random-string"`.
  2. The attacker calls `GET /problems/{id}/manage` with the forged token and retrieves all hidden test cases, hidden datasets, and reference solutions.
- **Recommended Fix:**
  1. Generate a cryptographically random 64-byte hex `SECRET_KEY` (`python -c "import secrets; print(secrets.token_hex(32))"`) in `.env` and `backend/.env`.
  2. Introduce a separate `GRADER_INTERNAL_TOKEN` environment variable for Backend ↔ Grader RPC authentication instead of reusing `SECRET_KEY`.
  3. In `backend/app/auth.py`, fail closed on startup (`raise RuntimeError(...)`) when `EXECUTION_ENV == "production"` if `SECRET_KEY` is missing, shorter than 32 characters, or equal to any known placeholder (`"code-clan-dev-secret-change-me"`, `"change-me-to-a-long-random-string"`).
- **Verification:**
  - Start the backend with `EXECUTION_ENV=production` and a default `SECRET_KEY`; confirm it refuses to boot with a clear configuration error.

---

### `SEC-004` — Server-Side Coding Test Timer, Start/End Window, and Post-Completion Lock Bypass
- **Severity:** **High**
- **Status:** **Confirmed Vulnerability**
- **Affected Components:**
  - `backend/main.py:1137-1293` (`POST /submissions` — `create_submission`)
  - `backend/main.py:2599-2633` (`POST /coding-tests/{test_id}/complete`)
  - `frontend/src/components/CodingWorkspace.jsx:394-419` (client-side `testSecondsLeft` timer)
- **Evidence:**
  - In `frontend/src/components/CodingWorkspace.jsx:394-419`, the coding test timer (`testSecondsLeft`) is calculated and enforced purely in React (`if (activeCodingTest && testSecondsLeft <= 0) return;` at `lines 768, 807`).
  - On the backend, when a student submits code via `POST /submissions` with `submission_type="coding_test"` and `coding_test_id=<id>` (`backend/main.py:1232-1253`):
    1. `create_submission` checks that the student is enrolled in the test and that the problem belongs to the test (`lines 1185-1208`), **but never checks**:
       - Whether `now < test.start_time` (submitting before the test starts).
       - Whether `now > test.end_time` (submitting after the test closes).
       - Whether `cts.status in ("completed", "submitted")` (submitting additional solutions after already finishing the test!).
       - Whether `now > cts.started_at + timedelta(minutes=test.duration)` (submitting after the student's individual duration timer has expired).
    2. Furthermore, `cts.started_at` is only set when the student makes their **first submission** (`backend/main.py:1244-1251`), because there is no `POST /coding-tests/{test_id}/start` endpoint called when the student opens the test in the browser!
- **Risk:**
  - Students can completely bypass timed examination limits: they can view test problems early (via `SEC-001`), solve them offline over several hours without starting `started_at`, or continue submitting via API after their timer expires or after clicking "Finish Test".
- **Attack Scenario:**
  1. A student opens a 30-minute coding test. Their `started_at` is not recorded on the server until they submit.
  2. The student takes 3 hours to write and test their code locally, then calls `POST /submissions` with `submission_type="coding_test"` for all test problems within 10 seconds, followed by `POST /coding-tests/{id}/complete`.
  3. Even if `started_at` was set 3 hours earlier, `POST /submissions` still accepts the submission because it never compares `datetime.utcnow()` against `cts.started_at + timedelta(minutes=test.duration)`.
- **Recommended Fix:**
  1. Add a dedicated `POST /coding-tests/{test_id}/start` endpoint (requiring `Depends(get_current_user)`) that validates `test.start_time <= now <= test.end_time`, sets `cts.started_at = now` and `cts.status = "in_progress"` if not already started, and returns the authoritative server `started_at` and remaining seconds.
  2. In `POST /submissions` (`backend/main.py:1185-1253`), when `sub.submission_type == "coding_test"`:
     - Verify `test.start_time` and `test.end_time` against `datetime.utcnow()`.
     - Verify `cts` exists and `cts.started_at is not None`.
     - Verify `cts.status not in ("completed", "submitted")`.
     - Verify `datetime.utcnow() <= cts.started_at + timedelta(minutes=test.duration) + timedelta(seconds=15)` (allowing a small 15-second network grace window).
- **Verification:**
  - Attempt `POST /submissions` with `submission_type="coding_test"` after `cts.status == "completed"` or after `started_at + duration`; confirm the backend returns `403 Forbidden` / `400 Bad Request`.

---

### `SEC-005` — Missing Rate Limiting on Authentication (`/auth/login`, `/auth/register`) and Graded Submissions (`POST /submissions`)
- **Severity:** **Medium-High**
- **Status:** **Confirmed Vulnerability**
- **Affected Components:**
  - `backend/main.py:236-258` (`_check_sample_rate_limit`)
  - `backend/main.py:378-438` (`POST /auth/register`, `POST /auth/login`)
  - `backend/main.py:1137` (`POST /submissions`)
- **Evidence:**
  - Rate limiting in `backend/main.py` exists **only** on `POST /submissions/run-samples` (`_check_sample_rate_limit(current_user.id)` at `line 1034`, 15 requests per 60 seconds).
  - `POST /auth/login` has no per-IP or per-email rate limit or lockout policy.
  - `POST /auth/register` has no per-IP rate limit.
  - `POST /submissions` (which enqueues persistent grading jobs in MySQL that spin up Docker containers for every public + hidden test case) has **no rate limit or per-student active-queued-job cap**.
  - Additionally, `_sample_run_timestamps` (`backend/main.py:240`) stores timestamps in an in-process Python dictionary; in `docker-compose.prod.yml:138` (`--workers 2`), each Uvicorn worker maintains separate memory.
- **Risk:**
  - **Credential brute-forcing:** Combined with the 6-character minimum password policy (`SEC-013`) and user email enumeration (`SEC-001`/`SEC-002`), an attacker can brute-force student or teacher passwords at hundreds of attempts per second.
  - **Grader Queue Denial of Service (DoS):** A single authenticated student can run a loop sending 500 `POST /submissions` requests for an ML or Deep Learning problem (`env_id="dl-torch"`), saturating the grader worker queue for hours and starving legitimate students during a practical exam.
- **Attack Scenario:**
  1. During a live coding test, a student runs a 5-line script sending 200 `POST /submissions` requests in 5 seconds.
  2. All 200 jobs are inserted into `submissions` with `status="queued"`. With `GRADER_MAX_CONCURRENT_JOBS=2`, the grader takes ~10–30 minutes to drain the queue, delaying all other students' results.
- **Recommended Fix:**
  1. Add a reusable rate-limiting helper (keyed by client IP + email for `/auth/login` at e.g. 10 attempts/minute, by client IP for `/auth/register` at 5/minute, and by `user.id` for `POST /submissions` at e.g. 10 submissions/minute).
  2. In `POST /submissions`, enforce a per-student active job cap (e.g., reject with `429 Too Many Requests` if the student already has `>= 3` submissions in `status in ("queued", "running")`).
- **Verification:**
  - Send 11 rapid `POST /auth/login` or `POST /submissions` requests and confirm `429 Too Many Requests` is returned.

---

### `SEC-006` — Unrestricted Payload Size and Missing Validation on Student Practical File Attachments (`attachment_content_b64`)
- **Severity:** **Medium**
- **Status:** **Confirmed Vulnerability**
- **Affected Components:**
  - `backend/app/schemas.py:400-405` (`AcademicPracticalStudentSubmit`)
  - `backend/main.py:2261-2324` (`POST /academic-practicals/{practical_id}/submit`)
  - `backend/main.py:1945-2009` (`_build_practical_response`)
- **Evidence:**
  - In `backend/app/schemas.py:400-405`:
    ```python
    class AcademicPracticalStudentSubmit(BaseModel):
        code: Optional[str] = Field(None, max_length=200_000)
        language: Optional[str] = Field("python", max_length=50)
        attachment_filename: Optional[str] = Field(None, max_length=255)
        attachment_content_b64: Optional[str] = None
        attachment_mime_type: Optional[str] = Field(None, max_length=100)
    ```
    Unlike `code` (`max_length=200_000`) and problem datasets (`MAX_DATASET_FILE_BYTES = 2 * 1024 * 1024` in `backend/main.py:487`), `attachment_content_b64` has **no `max_length` limit**, no base64 decoding validation, no filename sanitization (`_sanitize_dataset_filename` is not called on `attachment_filename`), and no MIME/extension allowlist.
  - Furthermore, `_build_practical_response` (`backend/main.py:1986`) sets `attachment_content_b64=None` in the response to keep list payloads small, and **there is no download endpoint** for teachers to retrieve a student's uploaded practical attachment.
- **Risk:**
  - A student can upload multi-megabyte base64 strings (up to MySQL `MEDIUMTEXT` 16 MB limit or FastAPI memory exhaustion) on every practical submission, bloating the database.
  - Unsanitized `attachment_filename` values could contain path characters or deceptive extensions.
  - Functional gap: teachers can see `attachment_filename` in their submission review, but cannot download the file content.
- **Recommended Fix:**
  1. Cap `attachment_content_b64` in `AcademicPracticalStudentSubmit` (e.g., `max_length=7_000_000` for a 5 MB decoded limit), validate base64 decoding, sanitize `attachment_filename`, and allowlist safe extensions (`.pdf`, `.zip`, `.ipynb`, `.py`, `.cpp`, `.c`, `.java`, `.js`, `.txt`, `.csv`, `.png`, `.jpg`).
  2. Add a teacher/owner-authenticated download endpoint `GET /academic-practicals/{practical_id}/submissions/{student_id}/attachment`.
- **Verification:**
  - Submit an attachment > 5 MB or invalid base64 to `POST /academic-practicals/{id}/submit` and confirm `400`/`422` rejection.

---

### `SEC-007` — Shared UID (`65534:65534`) Between Supervisor (`sandbox_runner.py`) and Student Child Process in `run_project` Mode
- **Severity:** **Medium**
- **Status:** **Confirmed Vulnerability (Inside Container Boundary Only — Does Not Escape Container or Forge Grades)**
- **Affected Components:**
  - `backend/sandbox/sandbox_runner.py:19-20, 419-504` (`run_project`)
  - `backend/app/grading/sandbox.py:678` (`"--user", "65534:65534"`)
- **Evidence:**
  - Both `/usr/local/bin/sandbox-runner` (PID 1 inside `codeclan-sbx-*`) and the student subprocess spawned by `subprocess.Popen` in `run_project` run under UID `65534:65534` (`nobody:nogroup`) in the same container PID namespace.
  - As explicitly noted in the developer comment at `backend/sandbox/sandbox_runner.py:19-20`, a student process running as the same UID has kernel permission to send signals (`kill(-1, SIGKILL)`) to the supervisor process or write a crafted JSON envelope to stdout before killing the supervisor.
  - **Why actual impact is limited:**
    1. All testcase grading comparisons (`exact`, `numeric_tolerance`, `structured_json`, `file_based`, `function_harness`, `ml_metrics`) happen **outside** the student container inside `backend/app/grading/worker.py:529-718`, which compares the extracted `stdout` / `files` against `tc.expected_output` held in the Grader Worker's memory.
    2. Custom scripts (`custom_script`) run in a **separate container** (`codeclan-evl-*`).
    3. Therefore, killing `sandbox_runner.py` and forging the JSON envelope **cannot** mark a failed hidden test case as `"Passed"` unless the student already knows the exact hidden expected output—however, a student **can** spoof the telemetry fields (`cpu_ms`, `wall_ms`, `max_rss_kb`, `timed_out: false`) reported in the JSON envelope!
- **Risk:**
  - Spoofing of per-testcase execution telemetry (`cpu_ms`, `max_rss_kb`, `wall_ms`) in `ExecutionMetrics`.
- **Recommended Fix:**
  - In future sandbox image hardening, either run `sandbox_runner.py` under a distinct non-root supervisor UID (if user namespaces/setpriv are used) or validate `wall_ms` and container OOM/timeout state externally from the Grader Worker wall clock and `docker inspect` state (`OOMKilled`, `ExitCode`) rather than trusting the inner JSON envelope's `timed_out`/`oom_killed` flags alone. (Note: `sandbox.py:728` already cross-checks `wall_ms > wall_limit` on the host side as a backstop).
- **Verification:**
  - Verify in `sandbox.py:728` that host-side `wall_ms` measurement catches timeouts even if the inner envelope claims `timed_out: false`.

---

### `SEC-008` — Client-Side Bearer Token Storage in `localStorage` & Lack of Server-Side Token Revocation
- **Severity:** **Medium**
- **Status:** **Confirmed Architectural Weakness / Missing Control**
- **Affected Components:**
  - `frontend/src/api.js:4-30` (`TOKEN_KEY = 'codeclan_token'`, `localStorage.getItem/setItem`)
  - `backend/app/auth.py:29, 68-90` (`TOKEN_TTL_SECONDS = 86400`, stateless HMAC token)
- **Evidence:**
  - `frontend/src/api.js` stores the raw bearer token and user profile in `window.localStorage`.
  - `backend/app/auth.py` issues stateless 2-part HMAC tokens valid for 24 hours (`86,400` seconds) with no `jti` (token ID), no server-side revocation table, and no `/auth/logout` endpoint.
  - Positive observation: `get_current_user` (`backend/app/auth.py:111`) queries `db.query(User).filter(User.id == user_id).first()` on every authenticated request and uses the database `User.role` rather than trusting `payload["role"]`, so role demotions or user deletions take effect immediately.
- **Risk:**
  - If any XSS vulnerability were ever introduced (e.g., via a future markdown renderer plugin), JavaScript could exfiltrate `localStorage.getItem('codeclan_token')`.
  - A logged-out token remains cryptographically valid until its 24-hour `exp` timestamp expires.
- **Recommended Fix:**
  - Add a `token_version` integer column (default `0`) or `last_logout_at` timestamp on `User` (or an in-memory/DB revoked-token blocklist) and a `POST /auth/logout` endpoint so logout immediately invalidates outstanding tokens.
  - Add a Content-Security-Policy (CSP) header in production to mitigate XSS token theft.
- **Verification:**
  - Call `POST /auth/logout` with an active token, then replay the same token against `GET /auth/me` and confirm `401 Invalid or expired token`.

---

### `SEC-009` — Unbounded Memory Loading & N+1 Query Amplification in Grouped Submissions and Overview Endpoints
- **Severity:** **Medium**
- **Status:** **Confirmed Vulnerability (Resource Exhaustion / DoS)**
- **Affected Components:**
  - `backend/main.py:1415-1446` (`GET /submissions/grouped/by-student`)
  - `backend/main.py:1506-1536` (`GET /submissions/grouped/by-problem`)
  - `backend/main.py:2720-2753` (`GET /leaderboard`)
  - `backend/main.py:2790-2840` (`GET /teacher/overview`)
- **Evidence:**
  - In `GET /submissions/grouped/by-student` (`line 1446`) and `GET /submissions/grouped/by-problem` (`line 1536`), the endpoint executes `submissions = q.order_by(Submission.id.desc()).all()` with **no `.limit()`**, loading every matching `Submission` ORM row (including up to 200 KB of `code` and `files_json` per row) into Python RAM before slicing `groups[skip : skip + limit]`.
  - In `GET /leaderboard` and `GET /teacher/overview`, `_student_progress(db, u)` (`lines 2756-2787`) is called inside a Python `for u in students:` loop, executing 5 separate SQL queries per student (`5 * N` queries).
- **Risk:**
  - Once the database accumulates thousands of multi-file submissions, calling `/submissions/grouped/by-student` or `/leaderboard` will cause high CPU/RAM spikes on the FastAPI backend.
- **Recommended Fix:**
  - Defer loading large text columns (`defer(Submission.code, Submission.files_json, Submission.test_results)`) or use SQL `GROUP BY` aggregates in `grouped/by-student` and `grouped/by-problem`.
  - Enforce `Query(100, ge=1, le=500)` bounds on `limit` across all list endpoints.
- **Verification:**
  - Confirm `grouped/by-student` does not load `Submission.code` or `Submission.files_json` for historical summary counts.

---

### `SEC-010` — Development `docker-compose.yml` Bind-Mounts Backend Code Read-Write Without Container Hardening, and `frontend/Dockerfile` Runs Vite Dev Server in Production Compose
- **Severity:** **Medium**
- **Status:** **Confirmed Configuration Weakness**
- **Affected Components:**
  - `docker-compose.yml:93-190` (`grader`, `backend`, `frontend`)
  - `docker-compose.prod.yml:168-184` (`frontend`)
  - `frontend/Dockerfile:1-13`
- **Evidence:**
  - `docker-compose.yml` (used for local development) bind-mounts `./backend:/app` read-write into both `grader` (`line 112`) and `backend` (`line 154`) without `read_only: true`, `cap_drop: [ALL]`, or `no-new-privileges:true`. (Note: `docker-compose.prod.yml` **properly fixes** `backend`, `grader`, and `docker-socket-proxy` by removing `./backend:/app` mounts and adding `read_only: true`, `cap_drop: [ALL]`, and `no-new-privileges:true`!)
  - However, even in `docker-compose.prod.yml:168-184`, the `frontend` container builds `frontend/Dockerfile`, which runs `CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]` as `root` on port `5173` without a production `npm run build` or Nginx static file server.
- **Risk:**
  - Running the Vite development server (`npm run dev`) in production exposes source maps, HMR WebSocket endpoints, and lower HTTP concurrency performance, and lacks production HTTP security headers (`Content-Security-Policy`, `X-Content-Type-Options`, `X-Frame-Options`).
- **Recommended Fix:**
  - Create a multi-stage `frontend/Dockerfile.prod` (`npm run build` -> `nginx:alpine` non-root with security headers) and reference it in `docker-compose.prod.yml`.
- **Verification:**
  - Inspect `docker-compose.prod.yml` and verify all services run non-root with production builds.

---

### `SEC-011` — Missing Database-Level `UniqueConstraint` on Enrollment & Mapping Tables
- **Severity:** **Low-Medium**
- **Status:** **Confirmed Missing Control (Potential Race Condition)**
- **Affected Components:**
  - `backend/app/models.py:474-551` (`AssignmentProblem`, `AssignmentStudent`)
  - `backend/app/models.py:626-731` (`CodingTestProblem`, `CodingTestStudent`)
  - `backend/app/models.py:978-1035` (`AcademicPracticalStudent`)
- **Evidence:**
  - None of the five join/enrollment tables define a SQL `UniqueConstraint` (e.g., `UniqueConstraint("coding_test_id", "student_id")`) in `__table_args__`.
  - Uniqueness is currently enforced in Python application code (`seen_sids` sets during teacher creation and `.first()` lookup in `backend/main.py:1234-1251`).
  - Under a concurrent race condition (two simultaneous `POST /submissions` requests for a student's first coding test submission when no `CodingTestStudent` row exists yet), both transactions can see `.first() is None` and insert duplicate `CodingTestStudent` rows.
  - Note: `_compute_student_xp_and_stats` (`backend/main.py:2686-2710`) safely deduplicates test XP in Python using `awarded_test_xp_by_test[cts.coding_test_id]`, so duplicate rows do **not** inflate XP, but they can cause ambiguous state reads when querying `.first()`.
- **Recommended Fix:**
  - Add `UniqueConstraint` declarations to `__table_args__` in `backend/app/models.py` and deduplicate any existing rows during startup migration in `backend/app/database.py`.
- **Verification:**
  - Inspect MySQL `SHOW INDEX FROM coding_test_students` to verify the composite unique key exists.

---

### `SEC-012` — Pre-Seeded Account Takeover via `POST /auth/register` & Weak Minimum Password Policy
- **Severity:** **Low-Medium**
- **Status:** **Confirmed Vulnerability**
- **Affected Components:**
  - `backend/main.py:378-405` (`POST /auth/register`)
  - `backend/app/schemas.py:35` (`UserRegister.password`)
- **Evidence:**
  - In `backend/main.py:381-393`:
    ```python
    existing = db.query(User).filter(User.email == payload.email).first()
    if existing:
        if existing.password_hash:
            raise HTTPException(status_code=400, detail="An account with this email already exists")
        existing.name = payload.name
        existing.role = payload.role if payload.role in ("student", "teacher") else "student"
        existing.password_hash = hash_password(payload.password)
    ```
    If the database has any legacy/pre-seeded `User` row where `password_hash` is `NULL`, anyone who knows that user's email (which can be listed via `SEC-001` or `SEC-002`) can call `POST /auth/register` with that email, overwrite their password, and even escalate their role to `"teacher"` (`payload.role in ("student", "teacher")`)!
  - Even more critically, look at `backend/main.py:394`:
    ```python
    role = payload.role if payload.role in ("student", "teacher") else "student"
    ```
    **Self-registration (`POST /auth/register`) allows any unauthenticated user to register themselves with `role: "teacher"`!**
  - While the frontend registration form or teacher portal may intend for teachers to self-register in an academic demo, on any real deployment allowing arbitrary users to pass `"role": "teacher"` to `POST /auth/register` grants full teacher privileges (viewing all hidden test cases, grading practicals, deleting assignments, creating custom evaluator scripts).
- **Risk:**
  - Instant privilege escalation to `"teacher"` by simply sending `{"name": "Attacker", "email": "x@test.com", "password": "password123", "role": "teacher"}` to `POST /auth/register`.
- **Attack Scenario:**
  1. A student registers a second account via `curl -X POST http://<server>:8000/auth/register -H "Content-Type: application/json" -d '{"name":"T","email":"t@x.com","password":"password","role":"teacher"}'`.
  2. The backend creates a `teacher` account and returns a valid teacher Bearer token.
  3. The student uses this teacher token to call `GET /problems/{id}/manage` and view all hidden test cases and reference solutions for ongoing exams.
- **Recommended Fix:**
  1. Restrict `POST /auth/register` so public self-registration always creates `role = "student"` unless either:
     - A valid teacher invite code (`TEACHER_REGISTRATION_CODE` env var) is supplied, OR
     - The request is authenticated by an existing teacher/admin.
  2. Do not allow overwriting `existing.role` on pre-seeded accounts during `register`.
  3. Increase minimum password length from `6` to `8` characters in `UserRegister`.
- **Verification:**
  - Call `POST /auth/register` with `"role": "teacher"` without a teacher invite code and verify the account is either rejected (`403`) or forced to `"student"`.

---

### `SEC-013` — Error Detail Reflection in `/execution/security-status` and `/internal/run-samples`
- **Severity:** **Low**
- **Status:** **Confirmed Information Disclosure**
- **Affected Components:**
  - `backend/main.py:296-298` (`get_execution_security_status`)
  - `backend/app/grading/worker.py:1333-1334` (`_handle_run_samples`)
- **Evidence:**
  - `backend/main.py:296-298` catches `Exception as exc` when contacting the grader worker and returns `f"GRADER_UNREACHABLE: {exc}"` in the JSON response (which reveals internal container hostnames/URLs such as `http://grader:8090/internal/runtime-status`).
  - `backend/app/grading/worker.py:1333-1334` returns `{"detail": f"Sample execution failed: {exc}"}` on unexpected 500 errors.
- **Risk:**
  - Internal hostname, port, and Python exception class disclosure to clients.
- **Recommended Fix:**
  - Log the full exception server-side (`logger.exception(...)`) and return a generic error string (`"Grader service temporarily unreachable"` / `"Internal sample execution error"`) to the client.
- **Verification:**
  - Trigger a grader connection error and verify no internal URLs or stack details appear in the HTTP response body.

---

### `SEC-014` — Custom Teacher Evaluator Script (`custom_script`) Trust Boundary & Secret Exposure Scope
- **Severity:** **Low (Informational / Defense-in-Depth)**
- **Status:** **Verified Mitigated by Container Isolation — Dependent on Teacher Role Security (`SEC-003`, `SEC-012`)**
- **Affected Components:**
  - `backend/app/grading/evaluators.py:746-814` (`eval_custom_script`)
  - `backend/sandbox/sandbox_runner.py:549-577` (`run_evaluator`)
- **Evidence:**
  - When a teacher configures a problem with `evaluation_type="custom_script"`, the teacher's Python script is executed by `eval_custom_script`.
  - Crucially, `eval_custom_script` does **not** run inside the Grader Worker process! Instead, it calls `run_evaluator_in_sandbox()`, which spawns a dedicated ephemeral Docker container (`codeclan-evl-<uuid>`) via the Docker Socket Policy Proxy with `--network none`, `--ipc none`, `--read-only`, `--cap-drop ALL`, `no-new-privileges`, and `--user 65534:65534`.
  - Therefore, a malicious or compromised teacher account writing a `custom_script` **cannot** access the Grader Worker's environment variables (`MYSQL_PASSWORD`, `SECRET_KEY`), cannot access the network, and cannot access the host filesystem.
  - However, because `SEC-012` currently allows any student to self-register as a `"teacher"`, a student could register a teacher account and create or edit problems. Fixing `SEC-012` and `SEC-003` closes this path completely.

---

### `SEC-015` — Unused / Legacy `POST /Users` Unauthenticated Endpoint Alongside `POST /users`
- **Severity:** **Medium**
- **Status:** **Confirmed Vulnerability**
- **Affected Components:**
  - `backend/main.py:444-454` (`create_user` mounted on both `@app.post("/users")` and `@app.post("/Users")`)
  - `backend/app/schemas.py:18-21` (`UserCreate`)
- **Evidence:**
  ```python
  @app.post("/users", response_model=UserResponse, status_code=201, tags=["Users"])
  @app.post("/Users", response_model=UserResponse, status_code=201, include_in_schema=False)
  def create_user(user: UserCreate, db: Session = Depends(get_db)):
      if db.query(User).filter(User.email == user.email).first():
          raise HTTPException(status_code=400, detail="Email already registered")
      db_user = User(name=user.name, email=user.email, role=user.role)
      db.add(db_user)
      db.commit()
      db.refresh(db_user)
      return db_user
  ```
  - `POST /users` (and `POST /Users`) has **no authentication dependency** (`Depends(require_teacher)` is missing!) and accepts `UserCreate(name, email, role)` where `role` is any string up to 50 characters (not even restricted by a regex, so `role="admin"` or `role="teacher"` is accepted!).
  - It creates a `User` row with `password_hash = None`, which can then be claimed with a password via `POST /auth/register` (`SEC-012`)!
- **Risk:**
  - Any unauthenticated caller can create arbitrary user accounts with `role="admin"` or `role="teacher"` via `POST /users`, and then set a password on that account via `POST /auth/register`.
- **Recommended Fix:**
  - Require `_teacher: User = Depends(require_teacher)` on `POST /users` (and `POST /Users`) and restrict `UserCreate.role` to `pattern="^(student|teacher)$"`.
- **Verification:**
  - Send an unauthenticated `POST /users` request and verify `401 Not authenticated`.

---

## Phase 1 — Project Structure, Stack Discrepancies & Architecture Review

### 1. Project Directory Structure

| Component | Path | Purpose |
| :--- | :--- | :--- |
| **FastAPI Backend Entrypoint** | `backend/main.py` (2,901 lines) | All REST API endpoints, auth dependencies, sample execution proxy, assignment/practical/coding-test/leaderboard logic. |
| **Authentication Module** | `backend/app/auth.py` (131 lines) | PBKDF2-HMAC-SHA256 password hashing, custom HMAC-SHA256 bearer token issue/verify, `get_current_user` & `require_teacher` dependencies. |
| **Database & Migrations** | `backend/app/database.py` (71 lines) | SQLAlchemy engine (`pool_pre_ping=True`) and idempotent startup `ALTER TABLE` schema migrations (`run_startup_migrations()`). |
| **ORM Models** | `backend/app/models.py` (1,047 lines) | 15 SQLAlchemy models (`User`, `Problem`, `TestCase`, `ProblemDataset`, `ProblemStarterFile`, `Submission`, `ExecutionMetrics`, `Assignment`, `AssignmentProblem`, `AssignmentStudent`, `CodingTest`, `CodingTestProblem`, `CodingTestStudent`, `AcademicPractical`, `AcademicPracticalStudent`). |
| **Pydantic Schemas** | `backend/app/schemas.py` (595 lines) | Request/response validation schemas, file limits, evaluation modes, and teacher/student response views. |
| **Sandbox Orchestrator** | `backend/app/grading/sandbox.py` (830 lines) | Ephemeral Docker container lifecycle (`docker create` → `docker inspect` verification → `docker start -i` tar streaming → cleanup), runtime detection (`runsc` vs `runc`). |
| **Grader Worker** | `backend/app/grading/worker.py` (1,442 lines) | Standalone grading daemon + internal HTTP server (`:8090`), `FOR UPDATE SKIP LOCKED` job claiming, stale lease reaper, orphan container cleanup, two-phase compilation/execution pipeline. |
| **Environment Registry** | `backend/app/grading/environments.py` (209 lines) | Defines all 8 specialized execution environments (`cp`, `datascience`, `ml`, `cv`, `nlp`, `dl-torch`, `dl-tf`, `scientific`), memory/CPU/PID/timeout caps, and package manifests. |
| **Evaluators** | `backend/app/grading/evaluators.py` (814 lines) | 7 evaluation modes (`exact`, `numeric_tolerance`, `structured_json`, `file_based`, `function_harness`, `ml_metrics`, `custom_script`). |
| **In-Container Supervisor** | `backend/sandbox/sandbox_runner.py` (620 lines) | Runs as `/usr/local/bin/sandbox-runner` inside `codeclan-sbx-*` and `codeclan-evl-*`, extracts tar input safely (`_safe_extract`), sets `prlimit` RLIMITs, executes student code, captures output files & telemetry JSON envelope. |
| **Docker Socket Policy Proxy** | `backend/policy_proxy/proxy.py` (175 lines) & `policy.py` (278 lines) | HTTP reverse proxy over `/var/run/docker.sock` enforcing strict container creation security policies and container ownership tracking. |
| **Sandbox Dockerfiles** | `backend/sandbox/Dockerfile`, `Dockerfile.pyenv`, `envs/requirements-*.txt` | Polyglot base sandbox image (Python, C, C++, Java 17, Node.js) and 7 specialized Python data science/ML/DL environment images. |
| **React Frontend** | `frontend/src/Root.jsx`, `App.jsx`, `api.js`, `components/StudentDashboard.jsx`, `CodingWorkspace.jsx`, `CodeClanMonacoEditor.jsx`, `ExecutionResultsPanel.jsx`, `starterTemplates.js`, `ui.jsx` | Student Dashboard, Practice Problems & Resizable Monaco Coding Workspace, Teacher Workspace, Auth Portal. |
| **Automated Test Suite** | `backend/tests/test_security_verification.py`, `test_universal_engine.py`, `test_feature_improvements.py`, `test_workspace_improvements.py` | Security policy proxy tests, sandbox isolation tests, evaluator tests, and workspace API tests. |

### 2. Technology Stack Verification & Discrepancies Against Specification

| Stack Item in Specification | Actual Implementation Found in Source Code | Discrepancy? |
| :--- | :--- | :--- |
| **React + Vite + JavaScript** | React `19.2.0` + Vite `7.3.1` (`frontend/package.json`). | Matches specification. |
| **Tailwind CSS** | **Not used.** `tailwindcss` is not installed in `frontend/package.json` or `vite.config.js`. Styling is implemented via custom CSS variables and stylesheets (`frontend/src/index.css`, `App.css`, `components/dashboard.css`). | **Discrepancy:** Custom CSS is used instead of Tailwind CSS. |
| **Monaco Editor** | `@monaco-editor/react` (`^4.7.0`) wrapped in `frontend/src/components/CodeClanMonacoEditor.jsx`. | Matches specification. |
| **FastAPI + Python + SQLAlchemy + MySQL** | FastAPI + SQLAlchemy 2.0 + `pymysql` + MySQL 8.0 (`docker-compose.yml`). | Matches specification. |
| **PBKDF2 Password Hashing** | `hashlib.pbkdf2_hmac("sha256", ..., 210_000)` with 16-byte random salt (`backend/app/auth.py:34-61`). | Matches specification. |
| **HMAC-Signed Bearer Tokens** | Custom 2-part token `<base64url_payload>.<base64url_hmac_sha256>` (`backend/app/auth.py:68-90`). Not a 3-part RFC 7519 JWT (no JWT header segment). | Minor format distinction (custom HMAC token vs RFC 7519 JWT). |

---

## Phase 2 — Authentication & Authorization Audit

### 1. Password Security (`backend/app/auth.py:34-61`)
- **Algorithm:** `pbkdf2_sha256` with `210,000` iterations (meets OWASP 2023/2024 PBKDF2-HMAC-SHA256 minimum recommendation of 210,000+ iterations).
- **Salt:** 16 bytes from `secrets.token_hex(16)` per password.
- **Comparison:** Constant-time comparison via `hmac.compare_digest(actual_dk, expected_dk)` (`line 58`), preventing timing side-channel attacks.
- **Storage:** Plaintext passwords are never logged or stored.
- **Gaps Identified:**
  - Minimum password length in `UserRegister` (`backend/app/schemas.py:35`) is `min_length=6`.
  - No password change or password reset flow is implemented.

### 2. Token Security (`backend/app/auth.py:68-120`)
- **Signing:** HMAC-SHA256 (`hmac.new(SECRET_KEY.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256)`), verified in constant time with `hmac.compare_digest(sig_b64, expected_sig)`.
- **Payload Claims:** `{"sub": user_id, "role": role, "exp": int(time.time()) + 86400}`.
- **Role Integrity Check:** Even though `role` is embedded in the token payload, `get_current_user` (`backend/app/auth.py:111`) loads the `User` row from MySQL by `User.id == payload.get("sub")` and returns the database `User` object. Thus, `require_teacher` checks the authoritative database `user.role`.
- **Gaps Identified:**
  - Fallback `SECRET_KEY = "code-clan-dev-secret-change-me"` (`SEC-003`).
  - No server-side token revocation / logout blocklist (`SEC-008`).

### 3. Role-Based Access Control (RBAC) & IDOR Matrix
- **Properly Protected Teacher Endpoints:**
  - Problem creation/update/delete/manage (`POST /problems`, `PUT /problems/{id}`, `DELETE /problems/{id}`, `GET /problems/{id}/manage`) all enforce `Depends(require_teacher)`.
  - Dataset & starter file management (`POST/DELETE /problems/{id}/datasets`, `POST/DELETE /problems/{id}/starter-files`) enforce `Depends(require_teacher)`.
  - Assignment, practical, and coding test mutations (`POST/PUT/DELETE /assignments`, `POST/PUT/DELETE /academic-practicals`, `POST /academic-practicals/{id}/review/{student_id}`, `POST/PUT/DELETE /coding-tests`) enforce `Depends(require_teacher)`.
  - Submission history (`GET /submissions`, `GET /submissions/{id}`, `GET /submissions/grouped/*`) enforces `Depends(get_current_user)` and filters `Submission.student_id == current_user.id` whenever `current_user.role not in ("teacher", "admin")` (`backend/main.py:1322, 1363, 1419, 1510`).
- **Broken Access Control / IDOR Vulnerabilities Found:**
  - `POST /auth/register` allows self-assigning `role="teacher"` (`SEC-012`).
  - `POST /users` (and `POST /Users`) has no auth and allows creating `role="teacher"` or `role="admin"` (`SEC-015`).
  - `GET /users` and `GET /users/{id}` allow any student to view all users (`SEC-002`).
  - `GET /assignments`, `GET /assignments/{id}`, `GET /coding-tests`, `GET /coding-tests/{id}`, `GET /leaderboard`, `GET /problems`, `GET /problems/{id}`, `GET /execution/security-status`, `GET /execution/metrics` have no authentication (`SEC-001`).

---

## Phase 3 — API Security Audit (Complete 36-Endpoint Inventory)

Every route registered in `backend/main.py` is audited below:

| # | Method & Path | Line | Auth Dependency | Required Role | Ownership / Scope Check | Input Validation | Rate Limit | Security Findings |
| :-: | :--- | :-: | :--- | :--- | :--- | :--- | :-: | :--- |
| 1 | `GET /` | 264 | None | Public | N/A | N/A | None | Safe health banner (`{"status": "ok"}`). |
| 2 | `GET /environments` | 270 | None | Public | N/A | N/A | None | Low risk; returns environment IDs and preinstalled library lists. |
| 3 | `GET /execution/security-status` | 281 | **None (Missing)** | Should be Teacher/Admin | N/A | N/A | None | **`SEC-001`, `SEC-013`**: Leaks host/sandbox kernel versions, runtime mode, and internal grader exception strings without auth. |
| 4 | `GET /execution/metrics` | 341 | **None (Missing)** | Should be Teacher/Admin | N/A | `window_hours` (`1..168`) | None | **`SEC-001`**: Exposes global queue depth and telemetry without auth. |
| 5 | `POST /auth/register` | 378 | None | Public | N/A | `UserRegister` (`min_length=6`) | **None** | **`SEC-005`, `SEC-012`**: Allows registering `role="teacher"`; overwrites pre-seeded null-password accounts; no rate limit. |
| 6 | `POST /auth/login` | 408 | None | Public | N/A | `UserLogin` | **None** | **`SEC-005`**: No brute-force rate limiting or account lockout. |
| 7 | `GET /auth/me` | 435 | `get_current_user` | Any Auth | Self (`current_user`) | Bearer token | None | Properly implemented. |
| 8 | `POST /users` & `POST /Users` | 444 | **None (Missing)** | Should be Teacher/Admin | N/A | `UserCreate` (unconstrained `role`) | **None** | **`SEC-015`**: Unauthenticated user creation with arbitrary `role`. |
| 9 | `GET /users` | 457 | `get_current_user` | **Any Auth (Too Broad)** | **Missing** | `role`, `skip`, `limit` | None | **`SEC-002`**: Any student can dump all student/teacher/admin accounts & emails. |
| 10 | `GET /users/{user_id}` | 471 | `get_current_user` | **Any Auth (Too Broad)** | **Missing** | `user_id: int` | None | **`SEC-002`**: Horizontal/vertical IDOR on user profiles. |
| 11 | `POST /problems` | 611 | `require_teacher` | Teacher / Admin | Teacher role | `ProblemCreate` | None | Properly protected; validates datasets & starter files. |
| 12 | `GET /problems` | 781 | **None (Missing)** | Should be Any Auth | Public view (`_build_public_problem_response`) | `difficulty`, `topic`, `skip`, `limit` | None | **`SEC-001`**: Unauthenticated access; note that hidden tests & hidden datasets ARE properly stripped. |
| 13 | `GET /problems/{problem_id}` | 802 | **None (Missing)** | Should be Any Auth | Public view (`_build_public_problem_response`) | `problem_id: int` | None | **`SEC-001`**: Unauthenticated access; hidden tests properly stripped. |
| 14 | `GET /problems/{problem_id}/manage` | 815 | `require_teacher` | Teacher / Admin | Teacher role | `problem_id: int` | None | Properly protected; returns full hidden test cases & `custom_evaluator_script` to teachers only. |
| 15 | `GET /problems/{problem_id}/datasets/{dataset_id}/download` | 668 | `get_current_user` (Optional) | Public for `visibility=="public"`, Teacher for `"hidden"` | Checks `ds.visibility == "hidden"` (`lines 688-695`) | `problem_id`, `dataset_id` | None | Properly blocks student/unauthenticated downloads of hidden datasets (`403`). |
| 16 | `POST /problems/{problem_id}/datasets` | 708 | `require_teacher` | Teacher / Admin | Teacher role | `DatasetCreate` (2 MB limit, filename sanitized) | None | Properly protected. |
| 17 | `DELETE /problems/{problem_id}/datasets/{dataset_id}` | 740 | `require_teacher` | Teacher / Admin | Teacher role | `problem_id`, `dataset_id` | None | Properly protected. |
| 18 | `POST /problems/{problem_id}/starter-files` | 753 | `require_teacher` | Teacher / Admin | Teacher role | `StarterFileCreate` | None | Properly protected. |
| 19 | `DELETE /problems/{problem_id}/starter-files/{file_id}` | 770 | `require_teacher` | Teacher / Admin | Teacher role | `problem_id`, `file_id` | None | Properly protected. |
| 20 | `PUT /problems/{problem_id}` | 828 | `require_teacher` | Teacher / Admin | Teacher role | `ProblemUpdate` | None | Properly protected. |
| 21 | `DELETE /problems/{problem_id}` | 839 | `require_teacher` | Teacher / Admin | Teacher role | `problem_id` | None | Properly protected. |
| 22 | `POST /submissions/run-samples` | 1023 | `get_current_user` | Any Auth | Loads only `TestCase.is_hidden == False` & public datasets | `SampleRunRequest`, `_validate_and_normalize_files` | **15/min/user** | Properly protected and rate-limited. |
| 23 | `POST /submissions` | 1137 | `get_current_user` | Any Auth | Forces `student_id = current_user.id` for students (`line 1152`) | `SubmissionCreate` | **None** | **`SEC-004`, `SEC-005`**: Missing coding-test timer/window check and missing submission rate limit. |
| 24 | `GET /submissions` | 1296 | `get_current_user` | Any Auth | Enforces `Submission.student_id == current_user.id` for students (`line 1322`) | Query filters, `skip`, `limit` | None | Properly protected; redacts hidden test outputs for students. |
| 25 | `GET /submissions/{submission_id}` | 1353 | `get_current_user` | Any Auth | Enforces `sub.student_id == current_user.id` for students (`line 1363`) | `submission_id: int` | None | Properly protected against IDOR (`403`). |
| 26 | `GET /submissions/grouped/by-student` | 1383 | `get_current_user` | Any Auth | Enforces `Submission.student_id == current_user.id` for students | Filters, `skip`, `limit` | None | **`SEC-009`**: Loads `.all()` rows into RAM before pagination. |
| 27 | `GET /submissions/grouped/by-problem` | 1479 | `get_current_user` | Any Auth | Enforces `Submission.student_id == current_user.id` for students | Filters, `skip`, `limit` | None | **`SEC-009`**: Loads `.all()` rows into RAM before pagination. |
| 28 | `POST /assignments` | 1779 | `require_teacher` | Teacher / Admin | Teacher role | `AssignmentCreate` | None | Properly protected. |
| 29 | `GET /assignments` & `GET /assignments/{id}` | 1830, 1869 | **None (Missing)** | Should be Any Auth | **Missing** (returns all students' names, emails & status) | `student_id`, `status`, `skip`, `limit` | None | **`SEC-001`**: Unauthenticated PII and assignment status leak. |
| 30 | `PUT /assignments/{id}` & `DELETE /assignments/{id}` | 1887, 1933 | `require_teacher` | Teacher / Admin | Teacher role | `AssignmentUpdate` | None | Properly protected. |
| 31 | `POST /academic-practicals` | 2012 | `require_teacher` | Teacher / Admin | Teacher role | `AcademicPracticalCreate` | None | Properly protected. |
| 32 | `GET /academic-practicals` & `GET /academic-practicals/{id}` | 2069, 2116 | `get_current_user` | Any Auth | Filters by `current_user.id` for students (`lines 2088, 2127`) | `status`, `skip`, `limit` | None | Properly scopes student views (`include_all_students=is_teacher`). |
| 33 | `PUT /academic-practicals/{id}`, `DELETE /academic-practicals/{id}`, `POST /academic-practicals/{id}/review/{student_id}` | 2145, 2245, 2327 | `require_teacher` | Teacher / Admin | Teacher role | `AcademicPracticalUpdate`, `AcademicPracticalTeacherReview` | None | Properly protected. |
| 34 | `POST /academic-practicals/{id}/run` & `POST /academic-practicals/{id}/submit` | 2198, 2261 | `get_current_user` | Student / Any Auth | Uses `current_user.id` & checks enrollment | `AcademicPracticalRunRequest`, `AcademicPracticalStudentSubmit` | None | **`SEC-006`**: `attachment_content_b64` in `/submit` has no size cap or file validation. |
| 35 | `POST /coding-tests`, `PUT /coding-tests/{id}`, `DELETE /coding-tests/{id}` | 2423, 2535, 2588 | `require_teacher` | Teacher / Admin | Teacher role | `CodingTestCreate`, `CodingTestUpdate` | None | Properly protected. |
| 36 | `GET /coding-tests` & `GET /coding-tests/{id}` | 2491, 2521 | **None (Missing)** | Should be Any Auth | **Missing** (accepts arbitrary `student_id` query param) | `student_id`, `skip`, `limit` | None | **`SEC-001`**: Unauthenticated access to any student's test status/score and pre-test problem list. |
| 37 | `POST /coding-tests/{test_id}/complete` | 2599 | `get_current_user` | Any Auth | Forces `student_id = current_user.id` for students (`line 2608`) | `test_id: int` | None | Properly scopes to `current_user.id`. |
| 38 | `GET /leaderboard` | 2720 | **None (Missing)** | Should be Any Auth | Returns all students' emails | N/A | None | **`SEC-001`**: Unauthenticated student email disclosure. |
| 39 | `GET /teacher/overview` | 2790 | `require_teacher` | Teacher / Admin | Teacher role | N/A | None | Properly protected (`Depends(require_teacher)`). |
| 40 | `GET /student/overview` | 2845 | `get_current_user` | Any Auth | Forces `student_id = current_user.id` for students (`line 2852`) | `student_id` (ignored for students) | None | Properly protected against IDOR. |

---

## Phase 4 — Code Execution Sandbox & Docker Socket Policy Proxy Audit

### 1. Docker Sandbox Container Flags (`backend/app/grading/sandbox.py:665-702`)
Every student execution container (`codeclan-sbx-<12-hex>`) and evaluator container (`codeclan-evl-<12-hex>`) is created via `_build_create_cmd` with the following verified flags:
- `--runtime <runsc|runc>` (explicitly specified from `detect_and_verify_sandbox_runtime()`).
- `--network none` (zero external or internal network connectivity; cannot reach MySQL `3306`, Backend `8000`, Grader `8090`, Proxy `2375`, or the internet).
- `--ipc none` (isolated IPC namespace).
- `--read-only` (immutable root filesystem).
- `--tmpfs /tmp:rw,noexec,nosuid,nodev,size=128m,uid=65534,gid=65534,mode=1777` (only `/tmp` is writable, and `noexec` prevents executing binaries written to `/tmp` except when C/C++ compilation explicitly enables `tmp_exec=True` with a smaller `64m` tmpfs while keeping `nosuid,nodev`).
- `--cap-drop ALL` (all Linux capabilities dropped).
- `--security-opt no-new-privileges` (prevents `setuid`/`setgid` privilege elevation).
- `--pids-limit <64..192>` (prevents fork bombs).
- `--memory <256m..1536m>` and `--memory-swap <same>` (hard cgroup memory cap with zero swap).
- `--cpus <1.0..2.0>` (CPU quota throttle).
- `--ulimit nofile=256:256`, `--ulimit core=0:0`, `--ulimit fsize=33554432:33554432` (caps open file descriptors at 256, disables core dumps, caps individual file writes at 32 MiB).
- `--user 65534:65534` (`nobody:nogroup`).
- `-e PYTHONDONTWRITEBYTECODE=1 -e HOME=/tmp -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 -e MKL_NUM_THREADS=1` (prevents OpenBLAS/OMP thread explosion inside numerical libraries).
- **Zero `-v` or `--mount` host bind mounts**: All source code, datasets, and test inputs are streamed into `/tmp` inside the container via a length-prefixed TAR stream over `stdin` (`docker start -a -i <container>`), and results are read back as a TAR stream over `stdout`.

### 2. Post-Create Verification Before `docker start` (`backend/app/grading/sandbox.py:354-420`)
Before starting any created container, `_verify_container()` calls `docker inspect` and asserts:
- `Privileged == "false"`
- `NetworkMode == "none"`
- `ReadonlyRootfs == "true"`
- `Binds == "[]"` (zero bind mounts)
- `User == "65534:65534"`
- `Devices == "[]"`
- `Runtime == expected_runtime`
If any assertion fails, `docker rm -f` is immediately executed before the container ever starts, and `SandboxSecurityError` is raised.

### 3. Docker Socket Policy Proxy (`backend/policy_proxy/policy.py` & `proxy.py`)
The Grader Worker does **not** mount `/var/run/docker.sock`. Instead, it communicates with `docker-socket-proxy` over the internal-only Docker bridge network `codeclan_control_net`.
`policy.py` enforces:
1. **HTTP Smuggling & Body Limits (`proxy.py:85-103`):** Rejects any request with `Transfer-Encoding` or multiple `Content-Length` headers, and caps body size at 1 MiB.
2. **Duplicate Case-Insensitive Key Rejection (`policy.py:130-156`):** Go's `encoding/json` in the Docker daemon matches JSON keys case-insensitively, which historically allowed attackers to bypass naive JSON proxies by sending `{"Privileged": false, "privileged": true}`. `policy.py` recursively lowercases all JSON keys, **rejects any payload with colliding keys**, and **re-serializes the normalized dictionary** (`json.dumps(norm)` at `line 262`) before forwarding to `dockerd`!
3. **Strict Endpoint Allowlist (`policy.py:67-118`):**
   - Completely blocks `exec`, `volumes`, `networks`, `swarm`, `nodes`, `secrets`, `configs`, `plugins`, `build`, `commit`, `push`, `pull`, `images/load`, `containers/prune`, and `system`.
   - Allows `POST /containers/create?name=<name>` only if `<name>` matches `^codeclan-(sbx|evl)-[a-z0-9][a-z0-9-]{2,60}$`.
   - Tracks created container IDs in `PolicyState.owned_ids` (`policy.py:55-64`) and only allows `inspect`, `start`, `stop`, `kill`, `wait`, `DELETE`, `logs`, and `archive` on container IDs that were created through the proxy during its lifetime! Thus, the Grader Worker cannot stop, inspect, or delete `codeclan-mysql-1`, `codeclan-backend-1`, or `codeclan-docker-socket-proxy-1`.
4. **Strict Container Body Validation (`policy.py:159-263`):**
   - Image must be in `ALLOWED_IMAGES` (`codeclan-sandbox:latest` or `codeclan-env-*`).
   - Command must be `["/usr/local/bin/sandbox-runner", "<run_batch|run_project|run_evaluator>"]` with empty `Entrypoint`.
   - Rejects `binds`, `mounts`, `volumesfrom`, `devices`, `devicecgrouprule`, `extrahosts`, `links`, `capadd`, `portbindings`, `publishallports`.
   - Forces `privileged == False`, `readonlyrootfs == True`, `networkmode == "none"`, `ipcmode == "none"`, `capdrop == ["ALL"]`, `securityopt == ["no-new-privileges"]`, `user == "65534:65534"`, `memory <= 2 GiB`, `memoryswap == memory`, `64 <= pidslimit <= 256`, and non-empty default `maskedpaths` & `readonlypaths`.

### 4. Runtime Security (`runsc` vs `runc`) & Live Host Verification
- In `backend/app/grading/sandbox.py:221-294`, `detect_and_verify_sandbox_runtime()` tests whether `runsc` (gVisor) is registered in the Docker daemon and boots a probe container reading `/proc/version` to confirm the gVisor user-space kernel is active.
- **Fail-Closed Policy:** When `EXECUTION_ENV=production` or `SANDBOX_REQUIRE_GVISOR=true` or `SANDBOX_ALLOW_DEV_FALLBACK=false`, absence of `runsc` sets `state.blocked = True` (`BLOCKED_UNSAFE_RUNTIME_GVISOR_REQUIRED`), refusing to execute any student code.
- **Live Verification on Current Host:** Because the current workstation runs Docker Desktop on Windows (WSL2 Linux 6.6.87.2-microsoft-standard-WSL2 without `runsc` installed) with `EXECUTION_ENV=development` and `SANDBOX_ALLOW_DEV_FALLBACK=true`, live execution currently runs in `DEGRADED_DEV_FALLBACK` (`runc`) mode with all container hardening flags active.

---

## Phase 5 — Universal Execution Engine Audit (All 8 Environments)

Audited `backend/app/grading/environments.py` and `backend/sandbox/envs/requirements-*.txt`:

| `env_id` | Docker Image | Memory | CPUs | PIDs | Compile / Case / Batch Timeout | Max Output | Pinned Requirements File |
| :--- | :--- | :-: | :-: | :-: | :-: | :-: | :--- |
| `cp` | `codeclan-sandbox:latest` | 256m | 1.0 | 64 | 15s / 5s / 30s | 1 MB | Base polyglot image (Python 3.11, GCC/G++, OpenJDK 17, Node.js) |
| `datascience` | `codeclan-env-datascience:latest` | 512m | 1.5 | 96 | 15s / 15s / 60s | 4 MB | `requirements-datascience.txt` (`numpy==1.26.4`, `pandas==2.2.2`, `scipy==1.13.1`, `matplotlib==3.9.0`, `seaborn==0.13.2`, `openpyxl==3.1.5`) |
| `ml` | `codeclan-env-ml:latest` | 768m | 1.5 | 128 | 15s / 25s / 90s | 4 MB | `requirements-ml.txt` (adds `scikit-learn==1.5.0`, `joblib==1.4.2`, `xgboost==2.0.3`, `statsmodels==0.14.2`) |
| `scientific` | `codeclan-env-scientific:latest` | 512m | 1.5 | 96 | 15s / 15s / 60s | 4 MB | `requirements-scientific.txt` (`numpy==1.26.4`, `scipy==1.13.1`, `sympy==1.12.1`, `networkx==3.3`, `matplotlib==3.9.0`) |
| `cv` | `codeclan-env-cv:latest` | 768m | 1.5 | 128 | 15s / 20s / 75s | 8 MB | `requirements-cv.txt` (`opencv-python-headless==4.10.0.84`, `pillow==10.3.0`, `scikit-image==0.24.0`, `imageio==2.34.1`) |
| `nlp` | `codeclan-env-nlp:latest` | 768m | 1.5 | 128 | 15s / 20s / 75s | 4 MB | `requirements-nlp.txt` (`nltk==3.8.1`, `regex==2024.5.15`, `scikit-learn==1.5.0`, `joblib==1.4.2`) |
| `dl-torch` | `codeclan-env-dl-torch:latest` | 1536m | 2.0 | 192 | 20s / 40s / 120s | 8 MB | `requirements-dl-torch.txt` (CPU-only PyTorch `torch==2.3.1+cpu`, `torchvision==0.18.1+cpu`) |
| `dl-tf` | `codeclan-env-dl-tf:latest` | 1536m | 2.0 | 192 | 20s / 45s / 120s | 8 MB | `requirements-dl-tf.txt` (`tensorflow-cpu==2.16.1`, `keras==3.3.3`, `h5py==3.11.0`) |

**Security Verification of Execution Environments:**
1. **All 8 images exist locally** and were verified via `docker images`.
2. **All packages are pre-installed at image build time (`backend/sandbox/Dockerfile.pyenv`)** with exact `==` version pins and `--no-cache-dir`. No `pip install` or internet download occurs at runtime (`--network none`).
3. **NLTK Corpora (`punkt`, `punkt_tab`, `stopwords`, `wordnet`, `averaged_perceptron_tagger`)** are pre-downloaded into `/usr/local/share/nltk_data` at Docker build time (`Dockerfile.pyenv:36-41`) so NLP assignments run 100% offline.
4. **Dataset Injection Isolation (`backend/app/grading/worker.py:424-441`):** Problem datasets are injected into `datasets/<sanitized_name>` inside the container's ephemeral `/tmp` tar payload. Student modifications to `datasets/*` inside the container only affect that container's ephemeral `/tmp` tmpfs and are destroyed when the container exits (`docker rm -f`), leaving the golden `ProblemDataset.data` blob in MySQL untouched.

---

## Phase 6 — Grader Worker Security & Reliability Audit

Audited `backend/app/grading/worker.py` (1,442 lines):
1. **Atomic Job Claiming (`lines 895-929`):** Uses `SELECT ... FROM submissions WHERE status = 'queued' ORDER BY id ASC LIMIT 1 FOR UPDATE SKIP LOCKED`, increments `attempts`, sets `status = 'running'`, `worker_id = WORKER_ID`, and `claimed_at = now`. Multiple grader worker replicas cannot double-claim the same submission.
2. **Stale Lease Recovery (`lines 932-969`):** `_reap_stale_jobs()` runs every `REAP_INTERVAL_SECONDS` (30s) and rescues submissions stuck in `running` for longer than `LEASE_TIMEOUT_SECONDS` (180s). If `attempts < MAX_ATTEMPTS` (3), the job is re-queued (`status = 'queued'`); otherwise it is marked `status = 'System Error'` so no submission remains stuck in `running` forever.
3. **Orphan Container Reaper (`backend/app/grading/sandbox.py:299-331`):** `reap_orphan_containers()` lists any stale `codeclan-sbx-*` / `codeclan-evl-*` containers older than 300s and removes them via `docker rm -f`.
4. **Internal RPC Endpoint Security (`lines 1255-1340`):**
   - Listens on port `8090` (`codeclan_app_net`, not published to the host in `docker-compose.yml`).
   - Validates `X-Internal-Token` using constant-time `hmac.compare_digest(token, INTERNAL_TOKEN)` (`line 1265`) on `/internal/run-samples` and `/internal/runtime-status`.
   - Enforces a 10 MiB body limit (`MAX_BODY = 10 * 1024 * 1024`) on `/internal/run-samples`.

---

## Phase 7 — Hidden Test Case & Evaluator Security Audit

### 1. Hidden Test Case Isolation Across All Code Paths
- **Problem Read APIs (`GET /problems`, `GET /problems/{id}`):** `_build_public_problem_response` (`backend/main.py:528-604`) explicitly filters `[tc for tc in (problem.test_cases or []) if not tc.is_hidden]`, filters `[d for d in (problem.datasets or []) if (d.visibility or "public") == "public"]`, and calls `_public_eval_config()` (`lines 511-525`) which deletes `custom_evaluator_script` from `evaluation_config`.
- **Sample Execution (`POST /submissions/run-samples`):** `backend/main.py:1049-1070` queries `.filter(TestCase.problem_id == payload.problem_id, TestCase.is_hidden == False)` and `.filter(ProblemDataset.problem_id == payload.problem_id, ProblemDataset.visibility == "public")`. Hidden test cases and hidden datasets are **never loaded from MySQL** during sample runs.
- **Graded Submissions (`GET /submissions`, `GET /submissions/{id}`, `POST /submissions`):** `_submission_to_response` (`backend/main.py:849-989`) checks `is_teacher`. When `is_teacher=False`, hidden test cases are excluded from `sample_results` and aggregated only into `HiddenTestsSummary(total=hidden_total, passed=hidden_passed, failed=hidden_failed)`. The student's `stdout`, `stderr`, `input`, and `expected_output` on hidden test cases are **never returned to the student**.

### 2. Evaluator Modes Audit (`backend/app/grading/evaluators.py`)
All 7 evaluation modes were audited line-by-line:
1. `exact` (`eval_exact`, `lines 262-310`): Line-ending normalization + trailing whitespace stripping inside the Grader Worker process. Safe.
2. `numeric_tolerance` (`eval_numeric_tolerance`, `lines 317-415`): Tokenizes floats/scientific notation, rejects `NaN`/`Inf` exploitation unless identical, enforces `abs_tol` and `rel_tol`. Safe.
3. `structured_json` (`eval_structured_json`, `lines 422-537`): Parses JSON with `json.loads`, enforces recursive comparison (`_json_compare`), required keys, float tolerance, and unordered array matching capped at `len(exp) <= 200` to prevent $O(N^2)$ algorithmic complexity DoS (`line 472`). Safe.
4. `file_based` (`eval_file_based`, `lines 544-631`): Compares student output files extracted from the sandbox tar stream (`output.csv`, `predictions.json`, etc.) against expected tabular/JSON/text output inside the Grader Worker. Safe.
5. `function_harness` (`build_python_function_harness`, `lines 126-255`): Generates `_cc_harness_runner.py` inside the student sandbox container, calls the student's function, writes results to a random 128-bit marker file `_cc_result_<secrets.token_hex(16)>.json` (`line 146`), and **verifies the returned output outside the container** inside `worker.py:553-582` against `tc_expected`! Even if student code guesses or overwrites the marker file inside the container, it still has to produce the exact expected return value for hidden test inputs to pass.
6. `ml_metrics` (`eval_ml_metrics`, `lines 638-739`): Pure Python implementations of `accuracy`, `f1_macro`, `f1_binary`, `precision_macro`, `recall_macro`, `mse`, `rmse`, `mae`, and `r2` evaluated in the Grader Worker against the student's `predictions.csv` and ground truth. Safe against NaN/Inf injection (`math.isnan(pred) or math.isinf(pred)` rejected at `line 691`).
7. `custom_script` (`eval_custom_script`, `lines 746-814`): Runs the teacher's custom evaluator script in a **separate sandboxed container (`codeclan-evl-*`)** with `--network none` and `--read-only`. Student code never sees `expected.txt` or `evaluator.py`.

---

## Phase 8 — Database Security Audit

1. **SQL Injection Prevention:** Every query across `backend/main.py`, `backend/app/auth.py`, and `backend/app/grading/worker.py` uses SQLAlchemy ORM parameterized filters (`.filter(Model.col == val)`). Raw SQL in `backend/app/database.py:34-67` (`run_startup_migrations`) uses static DDL strings with zero user input. **Zero SQL injection vulnerabilities exist.**
2. **MySQL Network & Port Exposure:**
   - In `docker-compose.yml:15-16` (development), MySQL exposes `3306:3306`.
   - In `docker-compose.prod.yml:10-22` (production), MySQL does **not** publish port `3306` to the host (`ports:` is omitted) and is reachable only on `codeclan_app_net`.
3. **Database Credentials:**
   - Configured via environment variables (`MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_ROOT_PASSWORD`, `DATABASE_URL`).
   - `.gitignore` properly ignores `.env` and `backend/.env` (`git status` confirmed neither `.env` nor `backend/.env` is tracked in git).
4. **Schema & Concurrency Gaps:**
   - Missing composite `UniqueConstraint` on `assignment_students`, `assignment_problems`, `coding_test_students`, `coding_test_problems`, and `academic_practical_students` (`SEC-011`).

---

## Phase 9 — File Upload & Archive Extraction Security Audit

1. **Multi-File Student Projects (`backend/main.py:992-1016` & `backend/app/schemas.py:139-145`):**
   - Capped at `MAX_PROJECT_FILES = 30` files, `200,000` characters per file, and `MAX_TOTAL_SOURCE_BYTES = 512 * 1024` (512 KB total).
   - `_validate_and_normalize_files()` enforces relative POSIX paths (`posixpath.normpath`), rejects leading `/`, `\`, `..`, empty filenames, and duplicate normalized paths.
2. **Problem Datasets (`backend/main.py:486-508, 708-737`):**
   - Capped at `MAX_DATASET_FILE_BYTES = 2 * 1024 * 1024` (2 MB per dataset) and `MAX_DATASET_TOTAL_BYTES = 6 * 1024 * 1024` (6 MB per problem).
   - `_sanitize_dataset_filename()` strips directory paths (`os.path.basename`), enforces `^[A-Za-z0-9._-]+$`, and rejects leading dots (`.env`, `.htaccess`).
3. **In-Container Tar Extraction (`backend/sandbox/sandbox_runner.py:116-194`):**
   - `_safe_extract()` enforces `MAX_PROJECT_BYTES = 64 * 1024 * 1024` and `MAX_FILES = 300`, verifies realpath containment inside `dest_dir`, and **silently skips/rejects all non-regular files** (`not member.isfile()`, blocking symlinks, hardlinks, FIFOs, character/block devices) and strips setuid/setgid mode bits (`chmod 0o600`).
   - Outbound workspace collection (`_collect_output_files`, `lines 364-411`) checks `os.path.islink(full)` and skips any symlinks created by student code, preventing symlink exfiltration of `/etc/passwd` or container files.
4. **Gap Found:**
   - Student academic practical attachments (`attachment_content_b64` in `POST /academic-practicals/{id}/submit`) lack size, base64, and filename validation (`SEC-006`).

---

## Phase 10 — Frontend Security Audit

Audited all files under `frontend/src/`:
1. **Cross-Site Scripting (XSS):**
   - Grep across `frontend/src/` confirmed **zero occurrences** of `dangerouslySetInnerHTML`, `innerHTML`, `outerHTML`, `document.write`, `eval(`, or `new Function(`.
   - All problem descriptions, student names, compiler `stderr`, and test outputs are rendered through React JSX text nodes, which automatically HTML-escape special characters.
2. **Token & Session Handling (`frontend/src/api.js:4-30`):**
   - Stores `codeclan_token` and `codeclan_user` in `localStorage` (`SEC-008`).
   - Automatically clears session and dispatches `codeclan:unauthorized` on HTTP `401`.
3. **Frontend vs. Backend Security Boundaries:**
   - **Editor Paste Warning (`frontend/src/components/CodeClanMonacoEditor.jsx:70-89`):** Displays a non-blocking banner when pasting large blocks (`>= 4` lines or `>= 120` chars) during practice/assignments, while explicitly allowing paste without warning when `isCodingTest` is true (`line 72`). Properly treated as a UX helper rather than a security control.
   - **Coding Test Countdown Timer (`frontend/src/components/CodingWorkspace.jsx:394-419`):** Currently enforced only in the frontend (`SEC-004`).

---

## Phase 11 — Rate Limiting & Abuse Prevention Audit

| Endpoint / Action | Current Rate Limit | Abuse Vector if Unprotected | Audit Verdict |
| :--- | :--- | :--- | :--- |
| `POST /submissions/run-samples` | **15 requests / 60s per user** (`_check_sample_rate_limit`, `backend/main.py:236-258`) | Interactive sandbox spam | **Implemented** (in-process memory per worker). |
| `POST /auth/login` | **None** | Password brute-forcing / credential stuffing | **Vulnerable (`SEC-005`)** |
| `POST /auth/register` | **None** | Automated mass account creation | **Vulnerable (`SEC-005`)** |
| `POST /submissions` | **None** | Grader worker queue flooding / starvation DoS | **Vulnerable (`SEC-005`)** |
| `POST /academic-practicals/{id}/run` | **None** | Calls `/internal/run-samples` on grader without calling `_check_sample_rate_limit` (`backend/main.py:2198-2242`)! | **Vulnerable (`SEC-005`)** — bypasses `/submissions/run-samples` rate limit! |

---

## Phase 12 — Competition, Timed Test & Assessment Integrity Audit

1. **Timed Coding Tests (`/coding-tests`):**
   - **Database & API:** `CodingTest`, `CodingTestProblem`, and `CodingTestStudent` models exist and support `duration`, `start_time`, `end_time`, `total_marks`, `xp_reward`, and per-student `started_at`, `submitted_at`, `score`, and `xp_awarded`.
   - **Critical Integrity Gap (`SEC-004`):** `POST /submissions` does not enforce `start_time`, `end_time`, `started_at + duration`, or post-completion locks on the server side, and `GET /coding-tests` exposes test problem lists without authentication (`SEC-001`).
2. **XP & Leaderboard Calculation (`backend/main.py:2639-2753`):**
   - **Server-Side & Idempotent:** XP is **never** accepted from the frontend request body. `_compute_student_xp_and_stats()` dynamically computes XP from MySQL records:
     - Practice problems: `First Passed submission per distinct problem_id` (`Easy=20`, `Medium=40`, `Hard=70`). Solving the same problem 50 times only awards XP once (`solved_problem_ids` set at `lines 2667-2676`).
     - Assignments: `+35 XP` per completed assignment (`AssignmentStudent.status == "completed"`).
     - Academic Practicals: `+40 XP` per evaluated practical (`status == "evaluated"`).
     - Coding Tests: `cts.xp_awarded` deduplicated by `cts.coding_test_id` (`lines 2691-2700`).
3. **Competitions Feature:**
   - In `frontend/src/components/StudentDashboard.jsx:445-580`, the **"Competitions"** tab is currently a static/UI showcase using `MOCK_COMPETITIONS` with no backend `Competition` table or `/competitions` endpoints (see Phase 17).

---

## Phase 13 — Logging, Monitoring & Error Handling Audit

1. **Compiler & Runtime `stderr` Sanitization (`backend/app/grading/worker.py:725-734`):**
   - `_sanitize_stderr()` replaces internal container workspace paths (`/workspace` and `/tmp/cc_work_[A-Za-z0-9_]+`) with `.` and truncates output to `4,000` characters before storing in MySQL or returning to the user.
2. **Execution Telemetry (`ExecutionMetrics` table & `GET /execution/metrics`):**
   - Records `job_type`, `submission_id`, `problem_id`, `language`, `env_id`, `runtime_used`, `queue_wait_ms`, `total_runtime_ms`, `compile_ms`, `exec_cpu_time_ms`, `peak_memory_kb`, `exit_code`, `verdict`, `timed_out`, `oom_killed`, and `internal_error`.
3. **Sensitive Data in Logs:**
   - Passwords, tokens, and hidden test expected outputs are not logged by `backend/main.py` or `worker.py`.
   - Minor exception string reflection in `/execution/security-status` and `/internal/run-samples` (`SEC-013`).

---

## Phase 14 — Configuration & Deployment Security Audit

| Check | `docker-compose.yml` (Dev) | `docker-compose.prod.yml` (Prod) | Audit Assessment |
| :--- | :--- | :--- | :--- |
| **MySQL Host Port `3306`** | Published (`3306:3306`) | **Not published** (internal `codeclan_app_net` only) | Prod is secure; bind dev to `127.0.0.1:3306:3306`. |
| **Docker Socket Proxy Port `2375`** | Internal `codeclan_control_net` (`internal: true`) | Internal `codeclan_control_net` (`internal: true`) | Secure in both. |
| **Grader Worker Port `8090`** | Internal `codeclan_app_net` (`expose: 8090`) | Internal `codeclan_app_net` | Secure in both. |
| **Container `read_only: true` & `cap_drop: [ALL]`** | Only on `docker-socket-proxy` | Enforced on `docker-socket-proxy`, `grader`, and `backend` | Prod is well-hardened (`SEC-010`). |
| **Source Code Bind Mount (`./backend:/app`)** | Mounted read-write in `backend` & `grader` | **Removed** (uses immutable image layer) | Prod is secure. |
| **CORS Configuration (`backend/main.py:211-225`)** | Defaults to `http://localhost:5173,http://127.0.0.1:5173,...` (configurable via `CORS_ORIGINS` env var; rejects `*` with credentials) | Configurable via `CORS_ORIGINS` | Properly avoids wildcard `*` with `allow_credentials=True`. |
| **Frontend Server (`frontend/Dockerfile`)** | Runs `npm run dev -- --host 0.0.0.0` as `root` | Still runs `npm run dev` from `frontend/Dockerfile` | **`SEC-010`**: Needs production static build + Nginx. |

---

## Phase 15 — Dependency & Supply Chain Security Audit

### 1. Python Backend (`backend/requirements.txt`)
- Contains 10 packages: `fastapi`, `uvicorn[standard]`, `sqlalchemy`, `pymysql`, `pydantic`, `email-validator`, `cryptography`, `pytest`, `httpx`, `requests`.
- **Finding:** `backend/requirements.txt` uses unpinned package names (whereas `backend/sandbox/envs/requirements-*.txt` pins exact `==` versions). Pinning exact versions in `backend/requirements.txt` is recommended for reproducible builds and supply-chain safety.

### 2. Static Security Analysis (`bandit -r backend/app backend/main.py backend/policy_proxy backend/sandbox`)
- **Total Lines Scanned:** 8,215 lines of Python.
- **High Severity Issues Flagged by Bandit:** `1` (`B202: tarfile_unsafe_members` at `backend/sandbox/sandbox_runner.py:194`).
  - **Manual Verification of `B202`:** **False Positive.** Lines `151-194` of `sandbox_runner.py` implement a custom member-by-member validation loop (`_safe_extract`) that checks `not member.isfile()`, normalizes paths via `_safe_rel`, verifies `os.path.realpath` containment within `real_dest`, enforces total byte and file count caps, and calls `tf.extract(member, path=dest_dir, set_attrs=False)` followed by `os.chmod(target_path, 0o600)`.
- **Medium Severity Issues Flagged by Bandit:** `2` (`B104: hardcoded_bind_all_interfaces` binding `0.0.0.0` inside Docker containers for `worker.py:1349` on port `8090` and `policy_proxy/proxy.py:164` on port `2375`).
  - **Manual Verification of `B104`:** Expected inside Docker containers where network isolation is enforced by Docker bridge networks (`codeclan_app_net` and `codeclan_control_net`).

### 3. Frontend Dependencies (`frontend/package.json`)
- Lean runtime dependency list: `react`, `react-dom`, `react-router-dom`, `@monaco-editor/react`, `lucide-react`, `recharts`, `framer-motion`.

---

## Phase 16 — Existing Tests & Non-Destructive Security Testing Plan

### 1. Audit of Existing Test Suite (`backend/tests/`)
- `backend/tests/test_security_verification.py` (356 lines): Tests Docker Socket Policy Proxy rules (rejecting host binds, privileged mode, host networking, wrong user, case-collision JSON keys, unowned container access), production gVisor fail-closed blocking (`BLOCKED_UNSAFE_RUNTIME_GVISOR_REQUIRED`), hidden dataset download `403` enforcement, and `sandbox_runner.py` tar symlink/path-traversal rejection.
- `backend/tests/test_universal_engine.py`: Tests all 7 evaluators (`exact`, `numeric_tolerance`, `structured_json`, `file_based`, `function_harness`, `ml_metrics`, `custom_script`) and all 8 environment profiles.
- `backend/tests/test_feature_improvements.py` & `test_workspace_improvements.py`: Tests multi-file submissions, sample execution, academic practicals, coding tests, and workspace UI behavior.

### 2. Missing Security Tests (To Be Added After Audit Approval)
1. **Unauthenticated Endpoint Access Test:** Assert that unauthenticated requests to `/assignments`, `/coding-tests`, `/users`, `/leaderboard`, `/execution/security-status`, and `/execution/metrics` return `401`.
2. **Student Role Escalation & User Enumeration Test:** Assert that `POST /auth/register` with `role="teacher"` does not grant teacher privileges, that `POST /users` requires a teacher token, and that a student token calling `GET /users` receives `403`.
3. **Student PII Redaction Test:** Assert that a student calling `GET /assignments` or `GET /coding-tests?student_id=<other>` only sees their own status and zero peer email addresses.
4. **Coding Test Timer & Completion Lock Test:** Assert that `POST /submissions` with `submission_type="coding_test"` rejects submissions before `start_time`, after `end_time`, after `started_at + duration`, and after `status == "completed"`.
5. **Rate Limiting Test:** Assert that rapid requests to `/auth/login`, `/auth/register`, `/submissions`, and `/academic-practicals/{id}/run` return `429 Too Many Requests`.

---

## Phase 17 — Previously Discussed Features & Implementation Gaps

Every feature across the Student and Teacher workspaces was verified in both `frontend/src/` and `backend/`:

| Feature / Module | Status | Evidence & Notes |
| :--- | :--- | :--- |
| **Student Practice Problems & Resizable Monaco Workspace** | **Fully Implemented** | Clean language templates (`starterTemplates.js`), drag-resizable split panes, maximize/fullscreen toggle, multi-file tabs, custom input, and live sample runner (`CodingWorkspace.jsx`). |
| **Universal Execution Engine (8 Environments: `cp`, `datascience`, `ml`, `cv`, `nlp`, `dl-torch`, `dl-tf`, `scientific`)** | **Fully Implemented** | All 8 Docker images built and verified (`environments.py`, `Dockerfile.pyenv`). |
| **7 Automated Evaluators (`exact`, `numeric_tolerance`, `structured_json`, `file_based`, `function_harness`, `ml_metrics`, `custom_script`)** | **Fully Implemented** | Verified in `evaluators.py` and `worker.py`. |
| **Docker Socket Policy Proxy & Ephemeral Sandbox Runner** | **Fully Implemented** | Verified in `policy_proxy/` and `sandbox.py`. |
| **Hidden Test Cases & Hidden Datasets** | **Fully Implemented** | Stripped from student problem views, excluded from `/run-samples`, summarized as pass/fail counts on graded submissions. |
| **Student Submission History & Teacher Grouped Submission Review** | **Fully Implemented** | `/submissions`, `/submissions/grouped/by-student`, `/submissions/grouped/by-problem`. |
| **Assignments (Multi-Problem & Multi-Student Enrollment)** | **Fully Implemented** (Needs Auth Fix `SEC-001`) | Full CRUD, problem linking, auto-completion when all linked problems pass (`backend/main.py:1212-1230`). |
| **Academic Practicals (Code + Attachment + Teacher Marks/Feedback)** | **Partially Implemented** | Full CRUD, live code run, student submission, and teacher grading (`marks_obtained`, `feedback`, `evaluated`/`rejected`) work end-to-end, **but** lacks a teacher download endpoint for `attachment_content_b64` and lacks size validation (`SEC-006`). |
| **Timed Coding Tests** | **Partially Implemented** | Full CRUD, student test runner UI, auto-score aggregation, and XP rewards work, **but** lacks server-side `POST /coding-tests/{id}/start` and server-side timer/window enforcement in `POST /submissions` (`SEC-004`). |
| **XP & Leaderboard System** | **Fully Implemented** (Needs Auth Fix `SEC-001`) | Server-side idempotent calculation across practice problems, assignments, practicals, and coding tests (`_compute_student_xp_and_stats`). |
| **Teacher Dashboard, Student Roster & Analytics Overview** | **Fully Implemented** | `/teacher/overview`, problem manager, dataset/starter-file uploader, practical evaluator, and student progress tracking (`App.jsx`). |
| **Competitions Tab (Student Dashboard)** | **UI Only (Mock Data)** | `frontend/src/components/StudentDashboard.jsx:445-580` renders `MOCK_COMPETITIONS`; no backend `Competition` model or `/competitions` routes exist. |
| **Clans / Clan Chat / Collaborative Battles (Student Dashboard)** | **UI Only (Mock Data)** | `StudentDashboard.jsx:582-730` renders `MOCK_CLAN` and local chat state; no backend persistence or WebSocket endpoints exist. |
| **AI Mentor / Hints (Student Dashboard)** | **UI Only (Static/Simulated)** | Simulated local responses in `StudentDashboard.jsx`; no backend LLM integration. |

---

## Phase 18 — OWASP Top 10 & Online Judge Domain Security Review

| OWASP Top 10 (2021) / Domain Threat | Status in CodeClan | Associated Findings |
| :--- | :--- | :--- |
| **A01:2021 — Broken Access Control** | **Vulnerable** | `SEC-001` (10 unauthenticated GET endpoints), `SEC-002` (`/users` student enumeration), `SEC-012` (`POST /auth/register` allows `role="teacher"`), `SEC-015` (unauthenticated `POST /users`). |
| **A02:2021 — Cryptographic Failures** | **Partially Vulnerable** | Strong PBKDF2-SHA256 (`210k` rounds), but weak default `SECRET_KEY` fallback (`SEC-003`) and no TLS terminator in `docker-compose.prod.yml` (`SEC-010`). |
| **A03:2021 — Injection (SQLi, Command Injection, XSS)** | **Secure / Mitigated** | 100% SQLAlchemy ORM queries; `subprocess.run` calls use list arguments (`shell=False`); React JSX auto-escapes output. |
| **A04:2021 — Insecure Design (Online Judge Cheating / Timer Bypass)** | **Vulnerable** | `SEC-004` (coding test timer and completion lock enforced only in the browser, not on `POST /submissions`). |
| **A05:2021 — Security Misconfiguration** | **Partially Vulnerable** | `SEC-010` (`frontend/Dockerfile` runs Vite dev server in prod compose), `SEC-013` (exception string reflection). |
| **A06:2021 — Vulnerable and Outdated Components** | **Good** | Exact version pins in all 8 sandbox `requirements-*.txt`; `backend/requirements.txt` should also be pinned. |
| **A07:2021 — Identification and Authentication Failures** | **Vulnerable** | `SEC-005` (no login rate limiting), `SEC-008` (no server-side token logout invalidation), `SEC-012` (6-char password policy & pre-seeded account claim). |
| **A08:2021 — Software and Data Integrity Failures** | **Good** | Safe tar extraction (`_safe_extract`), policy proxy JSON key-collision protection, immutable datasets. |
| **A09:2021 — Security Logging and Monitoring Failures** | **Good** | `ExecutionMetrics` telemetry, structured worker logs, stderr path sanitization. |
| **A10:2021 — Server-Side Request Forgery (SSRF)** | **Secure / Mitigated** | Sandbox containers have `--network none`; backend makes outgoing HTTP requests only to fixed `GRADER_INTERNAL_URL`. |
| **Online Judge Domain — Sandbox Escape / Fork Bomb / Memory Bomb / Disk Bomb** | **Secure / Mitigated** | Enforced via `--pids-limit`, `--memory`/`--memory-swap`, `--tmpfs /tmp:size=128m,noexec`, `RLIMIT_FSIZE=32MB`, `--cap-drop ALL`, `no-new-privileges`, `policy_proxy`, and `runsc` in production. |

---

## Prioritized Remediation Roadmap (P0–P3)

### Priority 0 — Critical / Urgent (Must Fix Immediately Before Any Shared/LAN Use)

| ID | Remediation Task | Difficulty | Impact | Regression Risk |
| :-: | :--- | :-: | :-: | :-: |
| **P0-1** | **Block Teacher Self-Registration & Secure `POST /users` (`SEC-012`, `SEC-015`):** Force `role="student"` on public `POST /auth/register` unless a valid `TEACHER_INVITE_CODE` is provided (or require an existing teacher token); add `Depends(require_teacher)` to `POST /users` and `POST /Users`; disallow overwriting `role` on pre-seeded accounts. | Easy | Critical | Low (update any test that registers a teacher via `/auth/register` to pass the invite code or fixture). |
| **P0-2** | **Require Auth & Scope Student Data on Read Endpoints (`SEC-001`, `SEC-002`):** Add `Depends(get_current_user)` to `GET /problems`, `GET /problems/{id}`, `GET /assignments`, `GET /assignments/{id}`, `GET /coding-tests`, `GET /coding-tests/{id}`, and `GET /leaderboard`; restrict `GET /users` to `require_teacher` and `GET /users/{id}` to teacher or self; redact peer student lists/emails from student responses. | Easy–Medium | Critical | Low (frontend `api.js` already attaches `Authorization: Bearer <token>` on all `request()` calls!). |
| **P0-3** | **Harden `SECRET_KEY` & Separate `GRADER_INTERNAL_TOKEN` (`SEC-003`):** Generate strong random keys in `.env` / `backend/.env`, separate `GRADER_INTERNAL_TOKEN` from `SECRET_KEY`, and fail closed on startup when `EXECUTION_ENV=production` if default keys are present. | Easy | Critical | Very Low. |

### Priority 1 — High (Fix Before Classroom Assessments / Practical Exams)

| ID | Remediation Task | Difficulty | Impact | Regression Risk |
| :-: | :--- | :-: | :-: | :-: |
| **P1-1** | **Enforce Server-Side Coding Test Timers, Windows & Completion Lock (`SEC-004`):** Add `POST /coding-tests/{test_id}/start` to record `started_at` when a student begins a test; in `POST /submissions` (when `submission_type == "coding_test"`), enforce `start_time <= now <= end_time`, `cts.status not in ("completed", "submitted")`, and `now <= cts.started_at + duration (+ 15s grace)`; hide test problem IDs from students on `GET /coding-tests` until started. | Medium | High | Low (update `CodingWorkspace.jsx` to call `POST /coding-tests/{id}/start` when opening an active coding test). |
| **P1-2** | **Add Rate Limiting to Auth, Submissions & Practical Runs (`SEC-005`):** Add per-IP/user rate limits on `POST /auth/login` (10/min), `POST /auth/register` (5/min), `POST /submissions` (10/min + max 3 concurrent queued/running jobs per student), and apply `_check_sample_rate_limit` to `POST /academic-practicals/{id}/run`. | Easy–Medium | High | Very Low. |
| **P1-3** | **Validate & Cap Practical Attachments + Add Teacher Download Route (`SEC-006`):** Cap `attachment_content_b64` at ~5 MB decoded (`max_length=7_000_000`), validate base64 & filename/extension, and add `GET /academic-practicals/{id}/submissions/{student_id}/attachment` for teachers and the owning student. | Easy | Medium–High | Very Low. |

### Priority 2 — Medium (Performance, Session Hygiene & Database Constraints)

| ID | Remediation Task | Difficulty | Impact | Regression Risk |
| :-: | :--- | :-: | :-: | :-: |
| **P2-1** | **Add Server-Side Token Logout / Invalidation (`SEC-008`):** Add `POST /auth/logout` and an in-memory/DB revoked-token signature set (or `token_version` column on `User`). | Easy | Medium | Very Low. |
| **P2-2** | **Add SQL `UniqueConstraint` to Enrollment & Mapping Tables (`SEC-011`):** Add composite unique constraints on `assignment_students`, `assignment_problems`, `coding_test_students`, `coding_test_problems`, and `academic_practical_students`. | Easy | Medium | Low. |
| **P2-3** | **Optimize Grouped Submission Queries & Bound Pagination (`SEC-009`):** Defer heavy text columns (`code`, `files_json`, `test_results`) when computing grouped summaries and cap `limit` at `le=500`. | Medium | Medium | Low. |
| **P2-4** | **Protect `/execution/security-status` & `/execution/metrics` and Sanitize Error Strings (`SEC-001`, `SEC-013`):** Restrict detailed execution telemetry to teachers or redact kernel/internal exception strings for non-teachers. | Easy | Medium | Low (verify frontend workspace banner if it polls `/execution/security-status`). |

### Priority 3 — Low (Production Packaging & Supply-Chain Polish)

| ID | Remediation Task | Difficulty | Impact | Regression Risk |
| :-: | :--- | :-: | :-: | :-: |
| **P3-1** | **Production Frontend Multi-Stage Dockerfile (`SEC-010`):** Build static assets (`npm run build`) and serve via non-root `nginx:alpine` with `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, and `X-Frame-Options: DENY` in `docker-compose.prod.yml`. | Easy–Medium | Medium | Low. |
| **P3-2** | **Pin Exact Package Versions in `backend/requirements.txt`:** Pin `==` versions matching the tested container environment. | Easy | Low | Very Low. |

---

## Final Recommendations — Direct Answers to All 22 Audit Questions

1. **Is the current CodeClan system safe for local academic demonstration?**
   - **Yes.** For a local demonstration or final-year viva on a presenter laptop, the Docker sandbox, Policy Proxy, Grader Worker, and hidden test isolation work reliably and safely.
2. **Is the current CodeClan system safe for department server deployment?**
   - **Not until P0 and P1 fixes are applied (estimated ~1–2 days of work).** On a shared department LAN, students could currently query unauthenticated `/assignments` and `/users` endpoints (`SEC-001`, `SEC-002`), register a teacher account via `POST /auth/register` (`SEC-012`), or bypass coding test timers (`SEC-004`).
3. **Is the current CodeClan system safe for public internet deployment?**
   - **No.** In addition to P0 and P1 fixes, public internet deployment requires a Linux host with gVisor (`runsc`) installed (`EXECUTION_ENV=production`), a production Nginx/TLS frontend container (`SEC-010`), and strong rate limiting (`SEC-005`).
4. **Is the Docker sandbox strong enough to run untrusted student code?**
   - **Yes, at the container configuration level.** Every container runs with `--network none`, `--ipc none`, `--read-only`, `--cap-drop ALL`, `no-new-privileges`, `--user 65534:65534`, `--pids-limit`, `--memory`/`--memory-swap`, `noexec` `/tmp`, `prlimit` RLIMITs, zero bind mounts, and post-create `docker inspect` verification. For defence against Linux kernel syscall 0-days on a public server, install `runsc` (gVisor) on the Linux host so the existing gVisor code path in `sandbox.py` activates.
5. **Can student code access the host machine?**
   - **No.** Zero host directories or volumes are bind-mounted into `codeclan-sbx-*`, all capabilities are dropped, `ReadonlyRootfs` is enforced, and the Docker Socket Policy Proxy blocks `binds`, `mounts`, `devices`, and `privileged` mode.
6. **Can student code access the Docker socket?**
   - **No.** Only `docker-socket-proxy` mounts `/var/run/docker.sock`. Neither `backend`, `grader`, nor `codeclan-sbx-*` mounts the Docker socket, and `codeclan-sbx-*` has `--network none` so it cannot reach `tcp://docker-socket-proxy:2375` either.
7. **Can student code access the database?**
   - **No.** Student containers run with `--network none` (verified before `docker start`) and zero environment variables containing `DATABASE_URL` or `MYSQL_PASSWORD`.
8. **Can student code access hidden test cases?**
   - **No (once `SEC-012`/`SEC-015` teacher self-registration is closed).** During sample runs (`/run-samples`), hidden test cases are not even queried from MySQL. During graded runs (`/submissions`), hidden test expected outputs are compared outside the student container inside `worker.py` (or inside a separate `codeclan-evl-*` container for `custom_script`) and only `{total, passed, failed}` summary counts are returned to students.
9. **Can student code manipulate its own grading result?**
   - **No for pass/fail verdicts; partially for resource telemetry in `run_project` (`SEC-007`).** Because grading comparisons happen outside the student container in `worker.py`, student code cannot mark a wrong answer as `"Passed"`. Even in `function_harness` mode (`_cc_result_<128bit_hex>.json`), `worker.py` compares the returned value against `tc.expected_output` on the host side.
10. **Can one student access another student's submissions?**
    - **Not via `/submissions` or `/submissions/{id}`** (which properly enforce `Submission.student_id == current_user.id` and return `403`), **but yes for assignment/coding-test status and scores** via unauthenticated `GET /assignments` and `GET /coding-tests?student_id=<other_id>` (`SEC-001`).
11. **Can a student escalate privileges to teacher?**
    - **Yes, currently confirmed via `SEC-012` and `SEC-015`!** A student can pass `"role": "teacher"` to `POST /auth/register` (or `POST /users` followed by `POST /auth/register`) to obtain a valid teacher account and bearer token. This is the single highest-priority fix (`P0-1`).
12. **Can a student bypass coding test or competition timers?**
    - **Yes, currently confirmed (`SEC-004`).** `POST /submissions` does not check `test.start_time`, `test.end_time`, `cts.started_at + test.duration`, or `cts.status == "completed"`.
13. **Can a student overload the grader or backend?**
    - **Yes, currently confirmed (`SEC-005`).** While `POST /submissions/run-samples` is rate-limited to 15/min, `POST /submissions` and `POST /academic-practicals/{id}/run` have no rate limit or per-student active queued job cap.
14. **Can uploaded files or datasets compromise the server?**
    - **Datasets and multi-file projects are well-protected** (2 MB/512 KB limits, basename/POSIX path normalization, `_safe_extract` blocking symlinks/hardlinks/devices). **Academic practical attachments (`attachment_content_b64`) lack size limits (`SEC-006`)** and can bloat MySQL memory/storage.
15. **Are hidden datasets truly hidden from students?**
    - **Yes.** `_build_public_problem_response` filters out datasets where `visibility != "public"`, `GET /problems/{id}/datasets/{ds_id}/download` returns `403` to non-teachers for hidden datasets, and `/submissions/run-samples` excludes hidden datasets at the SQL query level.
16. **Are teacher custom evaluator scripts safe?**
    - **Yes.** `eval_custom_script` executes inside a separate ephemeral container (`codeclan-evl-*`) with `--network none`, `--read-only`, `--cap-drop ALL`, and `--user 65534:65534`, isolating the Grader Worker and host from arbitrary teacher Python code.
17. **Are passwords and tokens handled securely?**
    - **Password hashing is strong** (PBKDF2-HMAC-SHA256, `210,000` rounds, 16-byte salt, `hmac.compare_digest`), **but** `SECRET_KEY` has a weak default fallback (`SEC-003`), tokens are stored in `localStorage` without server-side logout invalidation (`SEC-008`), and the minimum password length is 6 characters (`SEC-012`).
18. **Are environment variables and secrets properly protected?**
    - `.env` and `backend/.env` are properly listed in `.gitignore` and are not committed to Git. However, `.env` still uses placeholder secrets (`SECRET_KEY=change-me-to-a-long-random-string`), `backend/.env` omits `SECRET_KEY`, and `SECRET_KEY` is shared with `GRADER_INTERNAL_TOKEN` (`SEC-003`).
19. **What are the top 5 security vulnerabilities that must be fixed immediately?**
    1. **`SEC-012` / `SEC-015`:** Public teacher self-registration on `POST /auth/register` (`"role": "teacher"`) and unauthenticated user creation on `POST /users`.
    2. **`SEC-001` / `SEC-002`:** Missing authentication & student PII/progress leakage on `GET /assignments`, `GET /coding-tests`, `GET /leaderboard`, `GET /problems`, `GET /execution/*`, and student access to `GET /users`.
    3. **`SEC-003`:** Hardcoded fallback `SECRET_KEY` shared with `GRADER_INTERNAL_TOKEN`.
    4. **`SEC-004`:** Missing server-side coding test timer, start/end window, and post-completion lock on `POST /submissions`.
    5. **`SEC-005`:** Missing rate limiting on `POST /auth/login`, `POST /auth/register`, `POST /submissions`, and `POST /academic-practicals/{id}/run`.
20. **What are the top 5 architectural improvements needed?**
    1. Separate `GRADER_INTERNAL_TOKEN` from user JWT `SECRET_KEY` and fail closed on default secrets.
    2. Add an authoritative `POST /coding-tests/{test_id}/start` endpoint and server-side exam state machine (`not_started` → `in_progress` → `completed` / `expired`).
    3. Add per-student active job concurrency limits and endpoint rate limiters on `/auth/*` and `/submissions`.
    4. Add SQL `UniqueConstraint`s on all five student/problem enrollment mapping tables (`SEC-011`) and defer heavy text columns in grouped submission queries (`SEC-009`).
    5. Replace the Vite dev server in `docker-compose.prod.yml` with a multi-stage production Nginx build serving static assets with security headers (`SEC-010`).
21. **Which previously discussed features are still incomplete?**
    - **Partially Implemented (minor backend gaps):**
      - Timed Coding Tests (missing server-side `/start` endpoint and server-side timer enforcement on `/submissions`).
      - Academic Practicals (missing teacher download endpoint and size cap for `attachment_content_b64`).
    - **UI-Only / Mock Placeholders in `StudentDashboard.jsx`:**
      - Competitions (`MOCK_COMPETITIONS`).
      - Clans & Clan Chat (`MOCK_CLAN`).
      - AI Mentor hints (simulated client-side responses).
22. **What exact order should we follow to fix the issues safely?**
    1. **Step 1 (Auth & RBAC Hardening — P0):** Fix `POST /auth/register` role restriction, `POST /users` teacher auth, `GET /users` teacher auth, and add `Depends(get_current_user)` + student scoping to `/assignments`, `/coding-tests`, `/problems`, `/leaderboard`, and `/execution/*`, plus `SECRET_KEY` / `GRADER_INTERNAL_TOKEN` separation.
    2. **Step 2 (Assessment Integrity & Rate Limiting — P1):** Add `POST /coding-tests/{id}/start`, enforce server-side coding test windows/duration/completion locks in `POST /submissions`, add rate limiting to `/auth/login`, `/auth/register`, `/submissions`, and `/academic-practicals/{id}/run`, and add validation + teacher download endpoint for practical attachments (`attachment_content_b64`).
    3. **Step 3 (Session, DB Constraints & Query Hardening — P2):** Add `POST /auth/logout` token revocation, add SQL `UniqueConstraint`s to enrollment tables, and optimize `/submissions/grouped/*` queries.
    4. **Step 4 (Regression & Security Test Verification — P2/P3):** Add automated security regression tests covering all `SEC-001` through `SEC-015` findings and run the full pytest suite against the live Docker stack.
