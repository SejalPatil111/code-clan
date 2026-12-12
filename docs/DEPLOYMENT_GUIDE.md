# CodeClan — Complete Local Development & Linux Production Deployment Guide

> **Security Note:** Never commit real passwords, `SECRET_KEY`, `GRADER_INTERNAL_TOKEN`, SMTP credentials, or API keys to Git. All examples below use safe placeholders.

---

## 1. Windows 11 Local Development Setup (Docker Desktop + WSL2)

Local development on Windows uses `docker-compose.yml` with `EXECUTION_ENV=development` (which permits Docker `runc` fallback with hardened flags since gVisor `runsc` is Linux-only).

### Prerequisites
- Windows 11 with WSL2 enabled
- Docker Desktop (running)
- Optional (for non-Docker scripts/tests): Python 3.11+, Node.js 20+

### Exact Commands (PowerShell)
```powershell
# 1. Copy environment template and populate local passwords/secrets
copy .env.example .env

# 2. Build and start all local services (MySQL, Redis, Sandbox, Policy Proxy, Grader, Report Worker, Backend, Frontend)
docker compose up -d --build

# 3. Verify all containers are healthy
docker compose ps

# 4. Check backend health
Invoke-RestMethod http://127.0.0.1:8000/health

# 5. Open Frontend -> http://localhost:5173 | API Docs -> http://localhost:8000/docs
```

---

## 2. Linux Production Server Requirements

| Tier | Students | CPU | RAM | Disk (SSD/NVMe) | OS |
|---|---|---|---|---|---|
| Department Lab | Up to 150 | 4 vCPU | 8 GB | 60 GB | Ubuntu 22.04 / 24.04 LTS (`x86_64` or `aarch64`) |
| College-Wide | 150–1,000 | 8 vCPU | 16 GB | 150 GB | Ubuntu 22.04 / 24.04 LTS (`x86_64` or `aarch64`) |
| Multi-Department | 1,000+ | 16 vCPU | 32 GB | 300 GB+ | Ubuntu 24.04 LTS + dedicated MySQL host |

Required firewall ports:
- `22/tcp` (SSH — restrict to admin IPs)
- `80/tcp` (HTTP — Let's Encrypt ACME challenge & automatic HTTPS redirect)
- `443/tcp` & `443/udp` (HTTPS & HTTP/3 via Caddy)
- Keep `3306`, `6379`, `8000`, `8090`, `2375` **closed** to the public internet (bound to `127.0.0.1` or internal Docker networks only).

---

## 3. Docker Installation (Ubuntu / Debian Linux)

```bash
sudo apt-get update -y
sudo apt-get install -y ca-certificates curl gnupg git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker
docker --version
docker compose version
```

---

## 4. gVisor (`runsc`) Installation & Verification (Mandatory for Production)

Production (`docker-compose.prod.yml`) enforces `EXECUTION_ENV=production`, `SANDBOX_REQUIRE_GVISOR=true`, `SANDBOX_ALLOW_DEV_FALLBACK=false`, and `PROXY_ALLOWED_RUNTIMES=runsc`. If gVisor is missing, the grader **fails closed** and refuses to run untrusted student code.

```bash
# Install and register gVisor (runsc) in /etc/docker/daemon.json
sudo bash scripts/install-gvisor-linux.sh

# Run full Linux pre-flight verification (OS, Docker, runsc, Sentry kernel, network isolation, .env, Compose)
bash scripts/verify-prod-linux.sh
```

---

## 5. Redis Setup

Redis (`redis:7-alpine`) is included in both `docker-compose.yml` and `docker-compose.prod.yml` on the internal `backend_net` network with AOF persistence (`--appendonly yes`) and a 256 MB memory cap (`allkeys-lru`). It powers:
- Shared rate limiting across multiple FastAPI Uvicorn workers
- Asynchronous background report-generation job queue (`codeclan:report_queue`) and TTL job metadata

Verify Redis inside Docker:
```bash
docker compose -f docker-compose.prod.yml exec -T redis redis-cli ping
# Expected: PONG
```

---

## 6. MySQL Setup & Persistence

MySQL 8.4 runs on the `internal: true` `backend_net` network with `utf8mb4` collation and persistent named volume `mysql_data` (no public host port exposed in production).

---

## 7. Background Report Worker Setup

Heavy Excel (`.xlsx`), CSV-ZIP, PDF, and Word (`.docx`) reports are generated asynchronously by the `report-worker` container (`python -m app.services.report_worker`) reading from Redis and writing to the private `report_tmp` volume (`/var/lib/codeclan/reports`, owned by unprivileged UID `10001`).

- Default production replicas: `2` (configurable via `deploy.replicas` or `--scale report-worker=4`)
- Generated files expire automatically after `REPORT_JOB_TTL_SECONDS` (default `1800` seconds = 30 min) and are cleaned up by both the worker reaper and download expiry checks.
- Download endpoints re-verify owner ID, course membership, and expiry on every request and never expose report files via static web directories.

---

## 8. Domain & DNS Deployment Checklist

Before starting the `--profile https` Caddy container, configure the following records with your institution's DNS provider:

| Record Type | Host / Name | Target Value | TTL |
|---|---|---|---|
| `A` | `codeclan` (or `@`) | `<YOUR_LINUX_SERVER_PUBLIC_IPV4>` | 300 |
| `AAAA` (optional) | `codeclan` (or `@`) | `<YOUR_LINUX_SERVER_PUBLIC_IPV6>` | 300 |

Verify DNS propagation before starting Caddy:
```bash
dig +short codeclan.your-college.edu A
```

---

## 9. HTTPS Configuration (Caddy Reverse Proxy)

`deploy/Caddyfile` automatically:
- Obtains and renews Let's Encrypt TLS certificates for `{$DOMAIN}` using `{$ACME_EMAIL}`
- Redirects all HTTP (`:80`) requests to HTTPS (`:443`)
- Sets `Strict-Transport-Security`, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and `Permissions-Policy` headers
- Proxies `/` and `/api/*` to `frontend:8080` (which proxies `/api/*` to FastAPI on the internal network) with WebSocket and streaming download support

---

## 10. Production Environment Variable Setup

```bash
cp .env.example .env
chmod 600 .env
```

Generate two **different** 48-byte random secrets:
```bash
python3 -c "import secrets; print('SECRET_KEY=' + secrets.token_urlsafe(48))"
python3 -c "import secrets; print('GRADER_INTERNAL_TOKEN=' + secrets.token_urlsafe(48))"
```

Minimum required production values in `.env`:
```env
EXECUTION_ENV=production
DOMAIN=codeclan.your-college.edu
ACME_EMAIL=admin@your-college.edu
CORS_ORIGINS=https://codeclan.your-college.edu
APP_PUBLIC_URL=https://codeclan.your-college.edu
COOKIE_SECURE=true
SECRET_KEY=<generated-random-secret-1>
GRADER_INTERNAL_TOKEN=<generated-random-secret-2-different>
MYSQL_DATABASE=codeclan
MYSQL_USER=codeclan_user
MYSQL_PASSWORD=<strong-url-safe-password>
MYSQL_ROOT_PASSWORD=<strong-root-password>
REDIS_URL=redis://redis:6379/0
REPORT_JOB_TTL_SECONDS=1800
```

---

## 11. Database Migrations (Alembic)

Migrations run automatically on backend startup when `AUTO_MIGRATE=true`, or can be executed manually before rollout:
```bash
docker compose -f docker-compose.prod.yml exec -T backend alembic upgrade head
docker compose -f docker-compose.prod.yml exec -T backend alembic current
# Expected: 0009 (head)
```

---

## 12. Automated MySQL Backup Configuration

Backups use `backend/scripts/db_backup.py` with `--single-transaction`, gzip compression, SHA-256 checksum sidecars (`.sha256`), retention pruning, optional remote storage sync (`BACKUP_REMOTE_SYNC_CMD`), JSON-lines audit logging (`BACKUP_LOG_FILE`), and failure webhook alerting (`BACKUP_ALERT_WEBHOOK_URL`).

### Windows Local Development Backup (PowerShell)
```powershell
$env:BACKUP_MODE="docker"
$env:BACKUP_DIR="D:\codeclan-backups"
$env:BACKUP_RETENTION="14"
cd backend
.\venv\Scripts\python.exe scripts/db_backup.py backup
```

### Linux Production Automated Daily Backup (Cron)
```bash
sudo mkdir -p /var/backups/codeclan /var/log/codeclan
sudo chmod 700 /var/backups/codeclan

# Add to root crontab (`sudo crontab -e`) — runs daily at 02:30 UTC:
30 2 * * * cd /opt/codeclan && set -a && . ./.env && set +a && BACKUP_MODE=docker BACKUP_COMPOSE_FILE=docker-compose.prod.yml BACKUP_DIR=/var/backups/codeclan BACKUP_RETENTION=30 BACKUP_LOG_FILE=/var/log/codeclan/backup.log DATABASE_URL="mysql+pymysql://${MYSQL_USER}:${MYSQL_PASSWORD}@127.0.0.1:3306/${MYSQL_DATABASE}?charset=utf8mb4" /opt/codeclan/backend/venv/bin/python /opt/codeclan/backend/scripts/db_backup.py backup
```

### Optional Off-Site External Storage Sync (Provider-Agnostic)
Configure `rclone`, `rsync`, or S3-compatible CLI on the host and set in `.env`:
```env
BACKUP_REMOTE_SYNC_CMD="rclone copy {file} remote:codeclan-backups/"
```

---

## 13. Backup Verification & Disaster Recovery Restoration

### Safe Non-Destructive Restore Drill (Recommended Weekly)
Restores into an isolated temporary database (`codeclan_restore_drill_*`), verifies core table counts (`users`, `courses`, `problems`, `submissions`), and drops the temporary database without touching production:
```bash
python backend/scripts/db_backup.py verify /var/backups/codeclan/codeclan-YYYYmmdd-HHMMSS.sql.gz
python backend/scripts/db_backup.py test-restore /var/backups/codeclan/codeclan-YYYYmmdd-HHMMSS.sql.gz
```

### Full Production Disaster Recovery Restore
```bash
# 1. Stop writers (backend, grader, report-worker)
docker compose -f docker-compose.prod.yml stop backend grader report-worker

# 2. Restore verified backup (interactive DB name confirmation required unless --yes is passed)
BACKUP_MODE=docker BACKUP_COMPOSE_FILE=docker-compose.prod.yml \
  python backend/scripts/db_backup.py restore /var/backups/codeclan/codeclan-YYYYmmdd-HHMMSS.sql.gz

# 3. Verify migrations and restart services
docker compose -f docker-compose.prod.yml up -d
```

---

## 14. Production Application Startup

```bash
# Build all production images (including sandbox, grader, report-worker, backend, nginx frontend)
docker compose -f docker-compose.prod.yml --profile https build

# Start stack with automatic HTTPS (Caddy)
docker compose -f docker-compose.prod.yml --profile https up -d

# Run live post-deploy verification (health, Redis, gVisor)
bash scripts/verify-prod-linux.sh --live
```

---

## 15. Application Updates (Zero-Data-Loss Rollout)

```bash
# 1. Take a pre-upgrade backup
BACKUP_MODE=docker BACKUP_COMPOSE_FILE=docker-compose.prod.yml python backend/scripts/db_backup.py backup

# 2. Pull updated source code
git pull --ff-only

# 3. Rebuild and restart services cleanly
docker compose -f docker-compose.prod.yml --profile https up -d --build

# 4. Confirm migrations and health
docker compose -f docker-compose.prod.yml exec -T backend alembic current
bash scripts/verify-prod-linux.sh --live
```

---

## 16. Monitoring & Troubleshooting

```bash
# Container health & resource usage
docker compose -f docker-compose.prod.yml ps
docker stats --no-stream

# Tail logs per service
docker compose -f docker-compose.prod.yml logs -f --tail=100 backend
docker compose -f docker-compose.prod.yml logs -f --tail=100 grader
docker compose -f docker-compose.prod.yml logs -f --tail=100 report-worker
docker compose -f docker-compose.prod.yml logs -f --tail=100 caddy

# Check Redis async report queue depth
docker compose -f docker-compose.prod.yml exec -T redis redis-cli LLEN codeclan:report_queue
```

Common failure checks:
- **Grader unhealthy (`503`) in production**: `runsc` is missing or not registered in `/etc/docker/daemon.json`. Run `bash scripts/verify-prod-linux.sh`.
- **Report job stuck in `queued`**: Check `report-worker` logs and `redis-cli ping`.
- **Caddy TLS error**: Verify DNS `A`/`AAAA` records point to this host and ports `80`/`443` are open in firewall/cloud security group.
