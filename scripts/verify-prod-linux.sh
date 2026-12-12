#!/usr/bin/env bash
# =============================================================================
# CodeClan — Linux Production Deployment & gVisor (`runsc`) Verification Script
#
# Usage:
#   bash scripts/verify-prod-linux.sh          # Pre-flight checks (host, Docker, gVisor, .env, Compose)
#   bash scripts/verify-prod-linux.sh --live   # Also verify running containers, /health, & gVisor probe
# =============================================================================
set -euo pipefail

LIVE_MODE=false
if [[ "${1:-}" == "--live" ]]; then
  LIVE_MODE=true
fi

PASS=0
FAIL=0
WARN=0

ok()   { echo "  [PASS] $*"; PASS=$((PASS + 1)); }
fail() { echo "  [FAIL] $*" >&2; FAIL=$((FAIL + 1)); }
warn() { echo "  [WARN] $*"; WARN=$((WARN + 1)); }

echo "=================================================================="
echo " CodeClan Linux Production & gVisor Verification"
echo "=================================================================="

# 1. Linux OS & CPU architecture
echo "[1/7] Checking host OS and architecture..."
OS="$(uname -s)"
ARCH="$(uname -m)"
if [[ "${OS}" == "Linux" ]]; then
  ok "Host OS is Linux ($(uname -r))"
else
  fail "Host OS is ${OS}; production gVisor requires a Linux host."
fi
if [[ "${ARCH}" == "x86_64" || "${ARCH}" == "aarch64" ]]; then
  ok "Supported architecture: ${ARCH}"
else
  fail "Unsupported architecture: ${ARCH} (gVisor requires x86_64 or aarch64)"
fi

# 2. Docker Engine & Docker Compose v2
echo "[2/7] Checking Docker Engine and Compose v2..."
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  ok "Docker daemon reachable ($(docker --version))"
else
  fail "Docker daemon is not installed or not reachable."
fi
if docker compose version >/dev/null 2>&1; then
  ok "Docker Compose v2 available ($(docker compose version --short))"
else
  fail "Docker Compose v2 plugin is not available."
fi

# 3. gVisor (`runsc`) installation & Docker runtime registration
echo "[3/7] Checking gVisor (runsc) installation and runtime registration..."
if command -v runsc >/dev/null 2>&1; then
  ok "runsc binary found: $(runsc --version | head -n 1)"
else
  fail "runsc binary not found. Run: sudo bash scripts/install-gvisor-linux.sh"
fi

RUNTIMES="$(docker info --format '{{json .Runtimes}}' 2>/dev/null || echo '{}')"
if echo "${RUNTIMES}" | grep -q '"runsc"'; then
  ok "Docker daemon has 'runsc' runtime registered."
else
  fail "'runsc' is not registered in /etc/docker/daemon.json. Run: sudo runsc install && sudo systemctl restart docker"
fi

# 4. Live gVisor Sentry kernel & network isolation test
echo "[4/7] Running live gVisor isolation probe..."
if echo "${RUNTIMES}" | grep -q '"runsc"'; then
  DMESG_OUT="$(docker run --rm --runtime=runsc --network=none --read-only alpine sh -c 'dmesg 2>/dev/null | head -n 3; uname -a' 2>&1 || true)"
  if echo "${DMESG_OUT}" | grep -qiE 'gVisor|Starting gVisor'; then
    ok "gVisor Sentry kernel confirmed via live runsc container."
  else
    warn "runsc container ran, but dmesg did not print 'gVisor' banner (verify kernel version): ${DMESG_OUT}"
  fi
  if docker run --rm --runtime=runsc --network=none alpine sh -c 'ping -c 1 -W 1 1.1.1.1' >/dev/null 2>&1; then
    fail "Sandbox container with --network=none was unexpectedly able to reach external IP!"
  else
    ok "Network isolation verified (--network=none blocks outbound traffic)."
  fi
else
  fail "Skipping live gVisor probe because 'runsc' is not registered."
fi

# 5. Production Compose configuration validation
echo "[5/7] Validating docker-compose.prod.yml..."
if [[ -f "docker-compose.prod.yml" ]]; then
  if docker compose -f docker-compose.prod.yml config --quiet 2>/dev/null; then
    ok "docker-compose.prod.yml syntax and variable interpolation valid."
  else
    fail "docker-compose.prod.yml validation failed (check .env variables)."
  fi
else
  fail "docker-compose.prod.yml not found in current directory."
fi

# 6. Production .env security audit
echo "[6/7] Auditing production .env settings..."
if [[ -f ".env" ]]; then
  # Read values without printing secrets
  get_env() { grep -E "^${1}=" .env | tail -n 1 | cut -d= -f2- | tr -d '\r'; }
  EXEC_ENV="$(get_env EXECUTION_ENV)"
  SEC_KEY="$(get_env SECRET_KEY)"
  GRD_TOK="$(get_env GRADER_INTERNAL_TOKEN)"
  CORS_VAL="$(get_env CORS_ORIGINS)"
  MYSQL_PW="$(get_env MYSQL_PASSWORD)"

  if [[ "${EXEC_ENV}" == "production" ]]; then
    ok "EXECUTION_ENV=production"
  else
    warn "EXECUTION_ENV in .env is '${EXEC_ENV:-unset}' (docker-compose.prod.yml forces production, but set EXECUTION_ENV=production in .env too)."
  fi

  if [[ ${#SEC_KEY} -ge 32 && "${SEC_KEY}" != *"change-me"* ]]; then
    ok "SECRET_KEY meets >=32 char non-placeholder requirement."
  else
    fail "SECRET_KEY is missing, placeholder, or shorter than 32 characters."
  fi

  if [[ ${#GRD_TOK} -ge 32 && "${GRD_TOK}" != *"change-me"* && "${GRD_TOK}" != "${SEC_KEY}" ]]; then
    ok "GRADER_INTERNAL_TOKEN meets >=32 char requirement and differs from SECRET_KEY."
  else
    fail "GRADER_INTERNAL_TOKEN must be >=32 chars, non-placeholder, and different from SECRET_KEY."
  fi

  if [[ -n "${MYSQL_PW}" && "${MYSQL_PW}" != *"change-me"* ]]; then
    ok "MYSQL_PASSWORD is set to a non-placeholder value."
  else
    fail "MYSQL_PASSWORD is missing or still uses placeholder."
  fi

  if [[ "${CORS_VAL}" == https://* && "${CORS_VAL}" != *"*"* ]]; then
    ok "CORS_ORIGINS uses explicit https:// origin(s) without wildcards."
  else
    warn "CORS_ORIGINS ('${CORS_VAL}') should use explicit https://<DOMAIN> in production."
  fi
else
  fail ".env file not found. Copy .env.example to .env and populate strong production secrets."
fi

# 7. Live container health & backend security status (optional --live)
echo "[7/7] Checking live production stack..."
if [[ "${LIVE_MODE}" == "true" ]]; then
  docker compose -f docker-compose.prod.yml ps
  if curl -fsS http://127.0.0.1:8000/health | grep -q '"database":"ok"'; then
    ok "Backend /health reports database=ok."
  else
    fail "Backend /health check failed."
  fi
  if docker compose -f docker-compose.prod.yml exec -T redis redis-cli ping | grep -q "PONG"; then
    ok "Redis container responds PONG."
  else
    fail "Redis container health check failed."
  fi
else
  echo "  [INFO] Run with --live after 'docker compose -f docker-compose.prod.yml up -d' to verify live container health."
fi

echo "=================================================================="
echo " Summary: ${PASS} passed, ${WARN} warnings, ${FAIL} failed"
echo "=================================================================="
if [[ ${FAIL} -gt 0 ]]; then
  exit 1
fi
