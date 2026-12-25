# CodeClan Department LAN Deployment Guide

A complete, step-by-step installation and operations manual for deploying **CodeClan** on a central server in your college department and making it accessible to ~1,000 registered students and faculty over the department LAN.

---

## 1. Deployment Architecture

One dedicated department server (Linux strongly recommended for gVisor `runsc` kernel isolation) runs the entire CodeClan stack via Docker Compose. Student and teacher computers connect using only a modern web browser (Chrome, Edge, Firefox) — **nothing needs to be installed on student lab PCs**.

```text
  Student / Teacher Lab PCs on Department LAN (192.168.x.x / 10.x.x.x)
                     │
                     │  HTTPS (:443, recommended via Caddy)
                     │  OR Private LAN HTTP (:5173, explicit opt-in)
                     ▼
  ┌─────────────────────────────────────────────────────────────────────┐
  │           CENTRAL DEPARTMENT SERVER (Static LAN IP)                 │
  │                                                                     │
  │  ┌──────────────────────┐                                           │
  │  │ Caddy (:80 / :443)   │  (Optional --profile https TLS front door)│
  │  └──────────┬───────────┘                                           │
  │             ▼  (frontend_net)                                       │
  │  ┌──────────────────────┐      ┌──────────────────────────────┐     │
  │  │ Nginx Frontend :8080 │─────▶│ FastAPI Backend :8000 (x2)   │     │
  │  │ (Static React SPA +  │ /api │ Non-root appuser (UID 10001) │     │
  │  │  same-origin proxy)  │      └──────┬──────────┬────────┬───┘     │
  │  └──────────────────────┘             │          │        │         │
  │                             (backend_net: internal, no LAN ports)   │
  │                                       ▼          ▼        ▼         │
  │                           ┌───────────┐  ┌──────────┐  ┌──────────┐ │
  │                           │ MySQL 8.4 │  │ Redis 7  │  │ Report   │ │
  │                           │ (volume:  │  │ (queues, │  │ Worker   │ │
  │                           │mysql_data)│  │ rate lim)│  │ (x2)     │ │
  │                           └─────▲─────┘  └──────────┘  └──────────┘ │
  │                                 │                                   │
  │                           ┌─────┴───────────────┐                   │
  │                           │ Grader Workers (x2+)│                   │
  │                           └─────────┬───────────┘                   │
  │                         (docker_proxy_net: internal)                │
  │                                     ▼                               │
  │                           ┌──────────────────────────┐              │
  │                           │ Docker Socket Policy     │              │
  │                           │ Proxy (allowlisted imgs) │              │
  │                           └─────────┬────────────────┘              │
  │                                     ▼                               │
  │                           ┌──────────────────────────┐              │
  │                           │ Ephemeral Sandbox        │              │
  │                           │ Containers (--net=none,  │              │
  │                           │ runsc gVisor, UID 65534) │              │
  │                           └──────────────────────────┘              │
  └─────────────────────────────────────────────────────────────────────┘
```

### Network & Port Summary
| Port | Exposed on LAN? | Service | Notes |
| --- | --- | --- | --- |
| **443 / 80** | **Yes** (if using Caddy HTTPS) | `caddy` → `frontend` | Recommended for production LAN with internal DNS or campus domain. |
| **5173** (or **80**) | **Yes** (only if plain-HTTP LAN) | `frontend` (nginx) | Only expose when `FRONTEND_BIND_HOST=0.0.0.0` (plain-HTTP LAN fallback). |
| **8000** | **NO** (`127.0.0.1` only) | `backend` | Browser talks to `/api/*` via nginx same-origin proxy — never expose `:8000` to LAN. |
| **3306 / 3307** | **NO** (internal `backend_net`) | `mysql` | Never exposed to LAN. |
| **6379** | **NO** (internal `backend_net`) | `redis` | Never exposed to LAN. |
| **8090 / 2375** | **NO** (internal networks) | `grader` / `docker-socket-proxy` | Strictly isolated from LAN and backend. |

---

## 2. Server Hardware & Operating System Requirements

### Operating System
- **Recommended (Production-Secure):** **Ubuntu Server 22.04 LTS or 24.04 LTS (x86_64)** with **Docker Engine + Docker Compose v2** and **gVisor (`runsc`)** installed via `scripts/install-gvisor-linux.sh`.
- **Why Linux + gVisor?** CodeClan executes arbitrary student code. On Windows Docker Desktop (WSL2), gVisor (`runsc`) is unavailable and containers share the Linux kernel (`runc` fallback). Production (`docker-compose.prod.yml`) enforces `SANDBOX_REQUIRE_GVISOR=true` and fails closed if `runsc` is missing.

### Hardware Sizing (~1,000 Registered Students)
> **Realistic Concurrency Note:** 1,000 registered students does **not** mean 1,000 simultaneous code executions at the exact same second. Typical college lab usage is 30–60 students in a lab session, with 10–30 simultaneous submissions during an exam burst. Do not claim 1,000 simultaneous code executions on a single machine.

| Tier | Target Workload | CPU | RAM | SSD Storage | Network | Grader Replicas |
| --- | --- | --- | --- | --- | --- | --- |
| **Minimum** | ~1,000 registered, 10–20 concurrent code runs (CP languages) | 8 vCPU / cores | 16 GB | 250 GB NVMe/SSD | 1 Gbps Ethernet (static IP) | 2 |
| **Recommended** | ~1,000 registered, 25–50 concurrent runs + ML/DS/CV/NLP labs | 16 cores | 32–64 GB | 500 GB–1 TB NVMe SSD | 1 Gbps Ethernet (static IP) | 3–4 |

*Storage note:* The base sandbox + 7 prebuilt ML/DS/CV/NLP/PyTorch/TensorFlow images occupy ~8.5 GB of Docker disk space; reserve additional space for MySQL data, Docker build cache, and persistent `/backups` volume.

---

## 3. Fresh Production Installation (Step-by-Step)

Run all commands on the central Linux department server:

### Step 1: Clone the Repository
```bash
git clone <YOUR_INTERNAL_OR_GITHUB_REPO_URL> /opt/codeclan
cd /opt/codeclan
```

### Step 2: Install & Verify Docker + gVisor (`runsc`)
```bash
# Verify Docker Engine and Compose v2
docker --version
docker compose version

# Install and register gVisor (runsc) runtime on Ubuntu/Debian Linux
sudo bash scripts/install-gvisor-linux.sh
```

### Step 3: Create and Configure Production `.env`
```bash
cp .env.example .env
chmod 600 .env
```
Edit `.env` (see `CODECLAN_ENVIRONMENT_CONFIGURATION_GUIDE.md` for every variable). At minimum set:
- `MYSQL_DATABASE=codeclan_prod`
- `MYSQL_USER=codeclan_app`
- `MYSQL_PASSWORD=<strong-url-safe-password>`
- `MYSQL_ROOT_PASSWORD=<strong-root-password>`
- `SECRET_KEY=<48-byte-random-secret>`
- `GRADER_INTERNAL_TOKEN=<different-48-byte-random-secret>`
- `BACKUP_RESTORE_PASSWORD=<strong-restore-user-password>`
- `CORS_ORIGINS`, `APP_PUBLIC_URL`, `DOMAIN` (or private LAN HTTP settings)
- Department `SMTP_*` and `GEMINI_API_KEY`

### Step 4: Build Core Images & ML/Python Environments
```bash
# Build all core services + base CP sandbox
docker compose -f docker-compose.prod.yml build

# (Optional) Build preconfigured Python Data Science, ML, CV, NLP, Scientific, PyTorch, TF images
bash scripts/build-envs.sh
```

### Step 5: Start Database, Redis, Grader, Backend, Report Worker & Frontend
```bash
# Option A: With Caddy HTTPS (recommended when DOMAIN is set)
docker compose -f docker-compose.prod.yml --profile https up -d

# Option B: Plain-HTTP on private campus LAN (with FRONTEND_BIND_HOST=0.0.0.0 & ALLOW_PRIVATE_LAN_HTTP=true)
docker compose -f docker-compose.prod.yml up -d
```

### Step 6: Verify Clean Production Database & Migrations
Alembic migrations run automatically on startup (`AUTO_MIGRATE=true`). Verify the database is at latest revision and has **zero** temporary data:
```bash
docker compose -f docker-compose.prod.yml exec backend python -m scripts.init_production_db --verify-clean
```

### Step 7: Create the First Department Administrator (One-Time Bootstrap)
```bash
export BOOT_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
docker compose -f docker-compose.prod.yml exec \
  -e FIRST_ADMIN_BOOTSTRAP_TOKEN="$BOOT_TOKEN" \
  backend python -m scripts.manage_users bootstrap-first-admin \
  --email hod@yourcollege.edu \
  --name "Department Administrator" \
  --bootstrap-token "$BOOT_TOKEN"
unset BOOT_TOKEN
```

### Step 8: Provision Least-Privilege Backup Restore User
*(Prompts interactively for `MYSQL_ROOT_PASSWORD` once — root password is never persisted in the backend container environment.)*
```bash
docker compose -f docker-compose.prod.yml exec -it backend python -m scripts.provision_restore_user
```

### Step 9: Check Service Health & Production Verification
```bash
docker compose -f docker-compose.prod.yml ps
curl -s http://127.0.0.1:8000/health
sudo bash scripts/verify-prod-linux.sh
```
Every container (`mysql`, `redis`, `grader`, `backend`, `report-worker`, `frontend`, `docker-socket-proxy`) must show `Up (healthy)` (or `Up` for `docker-socket-proxy`).

---

## 4. LAN Access, Static IP, Firewall & HTTPS

### Finding & Assigning a Static LAN IP
- **Linux:** `ip -4 addr show` (note the Ethernet interface IP, e.g., `192.168.10.50`). Configure a DHCP reservation on the department router/switch for the server's MAC address, or set a static IP in `/etc/netplan/*.yaml`.
- **Windows (if testing):** `ipconfig` → IPv4 Address. Reserve via campus DHCP.
- **Internal DNS (Optional):** Ask campus IT to add an internal DNS A-record such as `codeclan.dept.local` → `192.168.10.50`.

### Firewall Rules
Allow **only** the web front door from the campus subnet — never open MySQL (`3306`), Redis (`6379`), or Backend (`8000`)!

- **Ubuntu (`ufw`):**
  ```bash
  # If using Caddy HTTPS:
  sudo ufw allow from 192.168.0.0/16 to any port 80 proto tcp
  sudo ufw allow from 192.168.0.0/16 to any port 443 proto tcp

  # OR if using plain-HTTP LAN fallback on port 5173:
  sudo ufw allow from 192.168.0.0/16 to any port 5173 proto tcp

  sudo ufw enable
  sudo ufw status
  ```
- **Windows Defender Firewall (if testing on Windows):**
  ```powershell
  New-NetFirewallRule -DisplayName "CodeClan LAN Web" -Direction Inbound -Protocol TCP -LocalPort 5173 -Action Allow -Profile Private
  ```

### Frontend → Backend LAN Communication
Because `frontend` (`nginx.conf`) serves the React SPA and proxies `/api/*` directly to `http://backend:8000` over Docker's internal `frontend_net`, `VITE_API_BASE_URL` stays `/api`. **No frontend rebuild is needed if the server's LAN IP changes** — simply update `CORS_ORIGINS` and `APP_PUBLIC_URL` in `.env` and restart `backend`.

### Accessing from Another Department Computer
1. Connect a lab PC to the same department LAN.
2. Open Chrome/Edge/Firefox and navigate to `https://codeclan.college.edu` (or `http://192.168.10.50:5173` in plain-HTTP LAN mode).
3. Verify the login page loads, sign in as the department administrator, and confirm `/api/health` returns `{"status":"ok","database":"ok"}`.

### HTTPS Recommendation
- **Recommended:** Use Caddy (`--profile https`) with a campus domain (`DOMAIN=codeclan.college.edu`) or internal CA certificate so login credentials and session cookies are encrypted on the LAN (`COOKIE_SECURE=true`, `ALLOW_PRIVATE_LAN_HTTP=false`).
- **Plain-HTTP LAN Fallback:** If no TLS certificate or internal CA is available on an isolated campus LAN, set `ALLOW_PRIVATE_LAN_HTTP=true`, `COOKIE_SECURE=false`, `FRONTEND_BIND_HOST=0.0.0.0`, and `CORS_ORIGINS=http://<STATIC_LAN_IP>:5173`.

---

## 5. First-Time Department Setup Sequence

1. Deploy clean production stack (`docker-compose.prod.yml`) and verify `--verify-clean` passes.
2. Bootstrap the first department administrator (`manage_users bootstrap-first-admin`).
3. Configure department SMTP email in `.env` and validate with `POST /admin/integrations/smtp/test`.
4. Configure department Gemini API key in `.env` and validate with `POST /admin/integrations/gemini/test`.
5. Log in as Admin and create academic **Courses / Years / Divisions / Batches / Clans**.
6. Invite actual department **Teachers** via official institutional emails.
7. Assign each teacher to their respective courses/clans (`owner` / `editor` / `viewer`).
8. Import actual **Students** via Bulk CSV/Excel Import (`GET /admin/users/bulk-import/template` → `preview` → `confirm`) or individually.
9. Validate roll numbers, course/clan memberships, and zero duplicate/missing students.
10. Have teachers create real coding practice questions, assignments, practicals, and coding tests.
11. Run a test student login, code submission, grading check, and report export.
12. Verify a Level-3 database backup completes (`POST /admin/data/backup` + restore test).
13. Open the platform to the department.

---

## 6. Backup, Off-Site Storage & Disaster Recovery

- **Persistent Docker Backup Volume:** Backups are stored in the named Docker volume `codeclan_backups` mounted at `/backups` (owned by `appuser`, UID 10001). It survives container restarts and rebuilds.
- **Daily Automated Schedule:** Runs automatically at `02:00 Asia/Kolkata` (`BACKUP_SCHEDULER_ENABLED=true`), performs daily Level-3 isolated restore verification, and prunes old backups per retention policy (`7` daily, `4` weekly, `3` monthly).
- **3-Level Verification:**
  - **Level 1:** File existence, non-zero size, SHA-256 checksum.
  - **Level 2:** Gzip decompression and SQL dump structural integrity (`CREATE TABLE`, `INSERT`, completion marker).
  - **Level 3:** Full restore into a temporary isolated MySQL database using the least-privilege `codeclan_restore_tester` account, verifying table row counts, then dropping the temporary database without touching production.
- **Local vs. Off-Site Backups:** Local backups in `codeclan_backups` protect against accidental deletion or software bugs, **not** server hardware failure or disk loss. Always configure `BACKUP_OFFSITE_TYPE=mounted_path` (department NAS/SMB/NFS mount) or `s3_compatible` (MinIO/S3/R2/B2) and verify `offsite_status=verified` in **Admin → Data Management**.
- **Permanent Deletion Safeguards:** Permanent batch purge and permanent clan deletion require `REQUIRE_RESTORE_TEST_FOR_PURGE=true`, a fresh Level-3 restore-verified backup ID, mandatory academic report export (for clans), and explicit confirmation phrases.
- **Manual Recovery Procedure:** See `docs/DATABASE_BACKUP_AND_RECOVERY.md` for full step-by-step MySQL restoration commands.

---

## 7. Email & Gemini Configuration

See `CODECLAN_ENVIRONMENT_CONFIGURATION_GUIDE.md` for complete SMTP & Gemini variable references, provider examples, live admin validation endpoints, and credential rotation procedures. Never commit real credentials to Git or paste them into documentation.

---

## 8. Starting, Stopping & Updating CodeClan

```bash
# Start services
docker compose -f docker-compose.prod.yml up -d

# Stop services SAFELY (preserves mysql_data, redis_data, codeclan_backups volumes)
docker compose -f docker-compose.prod.yml down

# Restart a single service (e.g., after editing .env)
docker compose -f docker-compose.prod.yml up -d --no-deps backend

# View live logs
docker compose -f docker-compose.prod.yml logs -f --tail=100 backend grader report-worker

# Update application code & rebuild safely
git pull
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec backend python scripts/db_upgrade.py

# Check health of all containers
docker compose -f docker-compose.prod.yml ps
```

> **CRITICAL WARNING:** **NEVER run `docker compose down -v` or `docker volume rm` in production!** The `-v` flag permanently deletes `mysql_data` and `codeclan_backups` volumes.

---

## 9. Troubleshooting

| Problem | Likely Cause & Fix |
| --- | --- |
| **Server unreachable from other LAN PCs** | Check server static IP (`ip a`), verify firewall allows `:443`/`:80` (or `:5173`), confirm `FRONTEND_BIND_HOST=0.0.0.0` (if not using Caddy), and verify client PC is on the same VLAN/subnet. |
| **Frontend loads but API fails (CORS / 403)** | Verify `CORS_ORIGINS` in `.env` exactly matches the browser URL (scheme + host + port, no trailing slash). If using plain-HTTP LAN, verify `ALLOW_PRIVATE_LAN_HTTP=true` and `COOKIE_SECURE=false`, then restart `backend`. |
| **Grader unhealthy / code execution blocked** | On Linux production, check `docker info | grep runsc`. Run `sudo bash scripts/install-gvisor-linux.sh` and restart Docker. Check `docker compose -f docker-compose.prod.yml logs grader docker-socket-proxy`. |
| **MySQL connection failure** | Check `docker compose -f docker-compose.prod.yml logs mysql`. Verify `MYSQL_PASSWORD` has no special URL-breaking characters (`@`, `:`, `/`, `?`, `#`). |
| **Email delivery failure** | Run `POST /admin/integrations/smtp/test` as Admin. Check outbound firewall port `587`/`465`, verify App Password, and inspect `backend` logs for `smtp_test_failed`. |
| **Gemini API errors (429 / 503)** | Run `POST /admin/integrations/gemini/test`. Check department quota/billing in Google AI Studio and verify `GEMINI_MODEL` is valid for the key. Core CodeClan continues working normally. |
| **Backup permission errors** | Ensure `/backups` inside `codeclan_backups` volume is owned by UID `10001` (`appuser`). Do not bind-mount a root-owned host folder without `chown -R 10001:10001`. |
| **Insufficient disk space** | Check `df -h` and `docker system df`. Run `docker image prune -f` (never `docker volume prune`!). Verify backup retention is pruning old dumps. |
| **LAN IP changed** | Update `CORS_ORIGINS` and `APP_PUBLIC_URL` in `.env`, then run `docker compose -f docker-compose.prod.yml up -d --no-deps backend`. Set a DHCP reservation to prevent future IP changes. |
| **Database restoration failure** | Verify `BACKUP_RESTORE_USER` (`codeclan_restore_tester`) was provisioned via `scripts/provision_restore_user.py` and `BACKUP_RESTORE_PASSWORD` matches `.env`. |

---

## 10. Pre-Launch Department IT Checklist

- [ ] Linux server provisioned with static LAN IP and >= 16 GB RAM (32 GB+ recommended).
- [ ] Docker Engine, Docker Compose v2, and gVisor (`runsc`) installed and verified.
- [ ] `.env` created with strong unique `SECRET_KEY`, `GRADER_INTERNAL_TOKEN`, `MYSQL_PASSWORD`, `MYSQL_ROOT_PASSWORD`, `BACKUP_RESTORE_PASSWORD`.
- [ ] Personal email and personal Gemini key replaced with department-controlled credentials.
- [ ] Firewall allows only `:80`/`:443` (or `:5173` on private LAN) and blocks `:3306`, `:6379`, `:8000`.
- [ ] `init_production_db --verify-clean` exits `0` (`Clean production ready? YES`).
- [ ] First administrator bootstrapped via one-time token and verified in `audit_logs`.
- [ ] `provision_restore_user.py` executed and a Level-3 restore-verified backup succeeded.
- [ ] Off-site backup target (`mounted_path` or `s3_compatible`) configured and verified.
- [ ] Tested login, code submission, grading, and report download from a **separate** LAN client PC.
