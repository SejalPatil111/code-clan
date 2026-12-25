# CodeClan Clean Production Initialization & Onboarding Guide

This guide documents how to initialize a **completely clean, empty production database** for your college department — with **zero development accounts, zero sample courses, and zero temporary coding problems/assignments/practicals/tests** — and then safely onboard your real administrator, teachers, and students.

---

## 1. Architecture & Safety Guarantees

1. **Zero automatic seeding in production:** CodeClan's startup (`backend/main.py` + `backend/app/db_migrate.py`) runs Alembic schema migrations ONLY (`alembic upgrade head`). It never inserts demo users, default admin passwords, or sample academic records.
2. **Existing data is never wiped on restart:** Restarting Docker containers or running `docker compose up -d` never truncates or resets the database.
3. **Strict database separation:**
   - Development: `codeclan` (local dev stack, `docker-compose.yml`)
   - Staging: `codeclan_staging`
   - Production: `codeclan_prod` (production stack, `docker-compose.prod.yml`)
4. **FK-aware initialization script (`backend/scripts/init_production_db.py`):**
   - Defaults to `--dry-run` (read-only inspection).
   - Never uses `TRUNCATE` or `FOREIGN_KEY_CHECKS=0`.
   - Requires explicit `--execute`, exact `--confirm-database <DB_NAME>`, and exact `--confirm-phrase "INITIALIZE CLEAN PRODUCTION DATABASE"`.
   - Always preserves `alembic_version` (and preserves `audit_logs`/`clan_deletion_jobs` unless `--clear-audit-history` is explicitly requested).

---

## 2. Database Table Classification & Foreign-Key Order

| Tier | Tables | Category | Production Init Behavior |
| --- | --- | --- | --- |
| **System / Migration** | `alembic_version` | Schema versioning | **ALWAYS PRESERVED** |
| **Governance / Audit** | `audit_logs`, `clan_deletion_jobs` | Audit & deletion trail | **PRESERVED by default** (cleared only with `--clear-audit-history` on pre-launch clones) |
| **Level 1 (Leaf Data)** | `submission_results`, `proctoring_events`, `penalty_events`, `mentor_messages`, `leaderboard_season_results` | Evaluation, proctoring, AI messages, season snapshots | Deleted first in FK order |
| **Level 2 (Links & Memberships)** | `academic_practical_students`, `assignment_students`, `coding_test_students`, `student_penalties`, `mentor_conversations`, `leaderboard_seasons`, `course_activities`, `course_memberships` | Enrollments, activity assignments, seasons | Deleted second in FK order |
| **Level 3 (Submissions & Assets)** | `submissions`, `assignment_problems`, `coding_test_problems`, `penalty_policies`, `test_cases`, `problem_datasets` | Submissions, test cases, datasets | Deleted third in FK order |
| **Level 4 (Activities & Clans)** | `academic_practicals`, `assignments`, `coding_tests`, `problems`, `courses` | Courses/clans and academic activities | Deleted fourth in FK order |
| **Level 5 (Root Identity)** | `users` | Accounts (admin, teacher, student) | Deleted last in FK order |

---

## 3. Step-by-Step Clean Production Initialization

### Case A: Brand-New Production Server (Recommended)
On a fresh server where `MYSQL_DATABASE=codeclan_prod` has a new `mysql_data` volume:

1. Start MySQL and backend containers:
   ```bash
   docker compose -f docker-compose.prod.yml up -d mysql redis
   docker compose -f docker-compose.prod.yml up -d --build
   ```
2. Verify the schema is at Alembic `head` and contains **zero** temporary records:
   ```bash
   docker compose -f docker-compose.prod.yml exec backend python -m scripts.init_production_db --verify-clean
   ```
   Expected output:
   - `Total application data rows : 0`
   - `Clean production ready?     : YES`
   - Exit code `0`.

### Case B: Cleaning a Pre-Launch Staging / Cloned Database (Explicitly Confirmed)
> **Warning:** Never run `--execute` on an active production database containing real student records. Take a verified backup first!

1. Inspect what would be affected (read-only dry-run):
   ```bash
   docker compose -f docker-compose.prod.yml exec backend python -m scripts.init_production_db --dry-run
   ```
2. Execute FK-ordered cleanup only after verifying the exact database name:
   ```bash
   docker compose -f docker-compose.prod.yml exec backend python -m scripts.init_production_db \
     --execute \
     --confirm-database codeclan_prod \
     --confirm-phrase "INITIALIZE CLEAN PRODUCTION DATABASE"
   ```
3. Re-verify clean state:
   ```bash
   docker compose -f docker-compose.prod.yml exec backend python -m scripts.init_production_db --verify-clean
   ```

---

## 4. Secure First-Administrator Bootstrap (One-Time Only)

CodeClan never ships a default admin username or password. The first department administrator is created once via the operator CLI using a one-time bootstrap token:

1. Generate a one-time bootstrap token and temporarily set it in `.env` (or pass it in the shell):
   ```bash
   export BOOT_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
   ```
2. Run the one-time bootstrap command (prompts interactively for a strong >= 12 character password so it never enters shell history):
   ```bash
   docker compose -f docker-compose.prod.yml exec \
     -e FIRST_ADMIN_BOOTSTRAP_TOKEN="$BOOT_TOKEN" \
     backend python -m scripts.manage_users bootstrap-first-admin \
     --email hod.aids@yourcollege.edu \
     --name "Dr. Department Admin" \
     --bootstrap-token "$BOOT_TOKEN"
   ```
3. **Automatic permanent lockout:** Once the first administrator exists, `bootstrap-first-admin` permanently refuses to run again (`First-admin bootstrap is permanently disabled because an administrator account already exists.`).
4. **Audit trail:** The creation is automatically recorded in `audit_logs` under action `first_admin_bootstrapped`.
5. Unset `BOOT_TOKEN` (and remove `FIRST_ADMIN_BOOTSTRAP_TOKEN` from `.env` if added).

---

## 5. Provisioning Least-Privilege Backup Restore User

Before opening the platform, provision the dedicated least-privilege MySQL user for Level-3 isolated restore drills (so production never uses MySQL `root`). When run interactively, it prompts once for `MYSQL_ROOT_PASSWORD` without storing it in the backend container:

```bash
docker compose -f docker-compose.prod.yml exec -it backend python -m scripts.provision_restore_user
```

---

## 6. Actual Teacher Onboarding

1. Sign in as the department Administrator at your CodeClan URL.
2. Open **Admin → User Management** (or use CLI `manage_users invite --role teacher`).
3. Create each teacher account using their **official institutional email address** and role `teacher`.
4. CodeClan emails each teacher a **one-time, expiring activation code** (or displays a manual fallback code if SMTP is not yet enabled).
5. The teacher opens CodeClan → **Create Account / Activate Invite**, enters their email + activation code, and chooses their own strong password.
6. The Administrator (or Course Owner) assigns each teacher to their specific **Courses / Divisions / Batches / Clans** (`owner`, `editor`, or `viewer`). Teachers can only access their assigned courses.

---

## 7. Actual Student Onboarding (Individual & Bulk CSV/Excel)

### Option A: Individual Student Creation
Admins or authorized teachers can create a student account, enroll them into a Course/Clan, and assign their official academic **Roll Number**.

### Option B: Bulk CSV / Excel Import (Recommended for 1,000+ Students)

1. **Download the sample CSV template:**
   - API: `GET /admin/users/bulk-import/template`
   - Columns supported (with configurable column mapping and flexible aliases):
     ```csv
     Roll Number,Student Name,Email,Course,Academic Year,Division,Batch,Clan
     101,Aarav Sharma,aarav.sharma@college.edu,Third Year AI & DS - Div A,Third Year,A,B1,Third Year AI & DS - Div A
     102,Diya Patel,diya.patel@college.edu,Third Year AI & DS - Div A,Third Year,A,B1,Third Year AI & DS - Div A
     ```
2. **Create your Courses/Clans first** (e.g., `First Year Div A`, `Second Year Div A`, `Third Year AI & DS - Div A`, `Fourth Year Div A`) so the import can match and enroll each student automatically.
3. **Preview & Validate before committing (`POST /admin/users/bulk-import/preview`):**
   - Checks email format, missing names, duplicate emails (within file and against DB), duplicate roll numbers (within file and against DB per course), and course/clan matching.
   - Returns `valid_rows`, `invalid_rows`, and a downloadable `error_report_csv` so IT staff/teachers can fix any spreadsheet issues before importing.
   - Supports custom `column_mapping` JSON (e.g. `{"roll_number": "PRN", "name": "Full Name"}`) so any college's roll number or spreadsheet format works without code changes.
4. **Confirm Import (`POST /admin/users/bulk-import/confirm`):**
   - Creates passwordless student accounts with expiring one-time activation codes (never plaintext passwords).
   - Enrolls students into their matched Course/Clan and assigns their Roll Number.
   - When `send_invites: true`, automatically emails activation instructions via department SMTP.
   - Records `bulk_student_import_confirmed` in `audit_logs`.

---

## 8. Academic Activity Setup

After teachers are onboarded and assigned to their courses:
- Teachers create real **Coding Practice Problems** (with public + hidden test cases and optional ML/DS datasets), **Assignments**, **Academic Practicals**, and **Coding Tests**.
- No fake or demo academic activities exist in the clean production database.
