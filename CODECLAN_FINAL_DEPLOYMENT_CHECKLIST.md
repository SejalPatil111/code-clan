# CODECLAN — FINAL PRODUCTION DEPLOYMENT CHECKLIST (UBUNTU SERVER)

**Target:** College Department Ubuntu Server 22.04 / 24.04 LTS (x86_64), Private Campus LAN (~1,000 students)  
**Pre-Deployment Verdict:** `CONDITIONALLY READY` — All software-level remediations are complete (252/252 backend tests passing, 0 npm vulnerabilities, resource limits & DB pool configured). Complete every `[MANUAL REQUIRED]` item below on the college Ubuntu server before go-live.

---

## 1. SERVER & OPERATING SYSTEM PREPARATION `[MANUAL REQUIRED]`
- [ ] Provision Ubuntu Server 22.04 LTS or 24.04 LTS (x86_64) — Recommended: 16 cores, 32–64 GB RAM, 500 GB+ NVMe SSD, 1 Gbps Ethernet.
- [ ] Configure a **static LAN IP** (campus DHCP reservation or `/etc/netplan/*.yaml`) and optional internal DNS record (e.g., `codeclan.dept.local`).
- [ ] Install Docker Engine and Docker Compose v2 plugin; confirm `docker --version` and `docker compose version`.
- [ ] Install and register **gVisor (`runsc`)**:
  ```bash
  sudo bash scripts/install-gvisor-linux.sh
  ```
- [ ] Confirm `runsc` appears in `docker info --format '{{json .Runtimes}}'` and `docker run --rm --runtime=runsc alpine dmesg | head -n 5` prints the gVisor Sentry banner.

## 2. ENVIRONMENT & SECRETS CONFIGURATION `[MANUAL REQUIRED]`
- [ ] Copy `.env.example` to `.env` and restrict permissions: `chmod 600 .env`.
- [ ] Set production database credentials (`MYSQL_DATABASE=codeclan_prod`, `MYSQL_USER=codeclan_app`, strong URL-safe `MYSQL_PASSWORD`, strong `MYSQL_ROOT_PASSWORD`).
- [ ] Generate two **distinct** 48-byte random secrets: `SECRET_KEY` and `GRADER_INTERNAL_TOKEN`.
- [ ] Confirm DB pool & production flags (`EXECUTION_ENV=production`, `DB_POOL_SIZE=10`, `DB_MAX_OVERFLOW=15`, `DB_POOL_TIMEOUT=30`, `REQUIRE_RESTORE_TEST_FOR_PURGE=true`, `BACKUP_RESTORE_USER=codeclan_restore_tester`, strong `BACKUP_RESTORE_PASSWORD`).
- [ ] Configure **department-owned SMTP** (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS`).
- [ ] Configure **department-owned Gemini API key** (`GEMINI_API_KEY`, `GEMINI_MODEL`).
- [ ] Configure **HTTPS (Recommended)** via Caddy (`DOMAIN`, `ACME_EMAIL`, `CORS_ORIGINS=https://<DOMAIN>`, `COOKIE_SECURE=true`, `ALLOW_PRIVATE_LAN_HTTP=false`, `FRONTEND_BIND_HOST=127.0.0.1`), **OR** explicit **Private LAN HTTP** (`ALLOW_PRIVATE_LAN_HTTP=true`, `COOKIE_SECURE=false`, `FRONTEND_BIND_HOST=0.0.0.0`, `CORS_ORIGINS=http://<STATIC_IP>:5173`, `APP_PUBLIC_URL=http://<STATIC_IP>:5173`).
- [ ] Configure **independent off-site backup destination** (`BACKUP_OFFSITE_TYPE=mounted_path` or `s3_compatible` or `rclone_cmd`).

## 3. BUILD, START & INITIALIZE CLEAN PRODUCTION DATABASE `[MANUAL REQUIRED]`
- [ ] Build production images:
  ```bash
  docker compose -f docker-compose.prod.yml build
  bash scripts/build-envs.sh   # optional ML/DS/CV/NLP/PyTorch/TF images
  ```
- [ ] Start stack (with `--profile https` if using Caddy TLS):
  ```bash
  docker compose -f docker-compose.prod.yml --profile https up -d
  # OR plain-HTTP LAN:
  docker compose -f docker-compose.prod.yml up -d
  ```
- [ ] Verify clean Alembic schema (`head` = `0012`) and zero demo/test rows:
  ```bash
  docker compose -f docker-compose.prod.yml exec backend python -m scripts.init_production_db --verify-clean
  ```
- [ ] Run one-time **First-Administrator Bootstrap**:
  ```bash
  export BOOT_TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
  docker compose -f docker-compose.prod.yml exec -it \
    -e FIRST_ADMIN_BOOTSTRAP_TOKEN="$BOOT_TOKEN" \
    backend python -m scripts.manage_users bootstrap-first-admin \
    --email hod@yourcollege.edu --name "Department Administrator" --bootstrap-token "$BOOT_TOKEN"
  unset BOOT_TOKEN
  ```
- [ ] Provision **least-privilege MySQL restore user** (prompts once for `MYSQL_ROOT_PASSWORD`):
  ```bash
  docker compose -f docker-compose.prod.yml exec -it backend python -m scripts.provision_restore_user
  ```

## 4. LIVE PRODUCTION VERIFICATION `[MANUAL REQUIRED]`
- [ ] Run Linux & gVisor verification script:
  ```bash
  sudo bash scripts/verify-prod-linux.sh --live
  ```
- [ ] Confirm `docker compose -f docker-compose.prod.yml ps` shows all services `Up (healthy)` and Grader reports `gvisor_verified: true`, `production_secure: true`.
- [ ] Trigger an initial backup + Level-3 isolated restore test + off-site sync and verify `restore_test_status: "verified"` and `offsite_status: "verified"`.
- [ ] Test department SMTP (`/admin/integrations/smtp/test`) and Gemini API (`/admin/integrations/gemini/test`) as Admin.
- [ ] Configure **UFW firewall**: allow ONLY SSH (`22` from admin subnet) and HTTPS (`443`/`80`) or LAN HTTP (`5173`); keep `3306`, `6379`, `8000`, `8090`, `2375` closed to the LAN.
- [ ] **Second-PC LAN Access Test:** Access CodeClan from a separate lab computer on the college LAN, log in as Admin, run a sample Python/C++ submission, and verify zero console/CORS errors.
- [ ] **Representative Load Test:** Run a controlled load test on the Ubuntu server with gVisor `runsc` enabled before large exams.
- [ ] **Server Reboot Recovery Test:** Reboot the Ubuntu server once before go-live and confirm all Docker Compose containers auto-start (`restart: always`) and become healthy.
- [ ] Create real Courses/Clans, invite real Teachers, and bulk-import real Students via CSV/XLSX preview + confirm.

## 5. COMPLETED SOFTWARE-LEVEL REMEDIATIONS (VERIFIED)
- [x] Fixed all 5 outdated backend test assertions & live teacher invite helper (**252/252 backend tests passing**).
- [x] Resolved moderate `semver` npm advisory (**0 vulnerabilities**, ESLint 0 errors, Vite build `8.29s`).
- [x] Removed unused 0-byte root `sandbox_runner.py`.
- [x] Added `deploy.resources.limits` for `mysql`, `redis`, `backend`, `frontend`, and `docker-socket-proxy` plus `--max-connections=200`.
- [x] Made SQLAlchemy `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT` configurable (`86` combined max connections <= `200`) and set safe default `SQL_ECHO=false`.
- [x] Fixed TLE-vs-MLE classification (`State.OOMKilled`), multi-worker backup scheduler race (`fcntl.flock`), and `provision_restore_user.py` interactive prompt.
