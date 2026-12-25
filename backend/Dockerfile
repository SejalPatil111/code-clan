# CodeClan backend: FastAPI + SQLAlchemy (PyMySQL driver)
# Python 3.11 matches the version used for local (non-Docker) development.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Install MySQL client tools (mysqldump + mysql) for complete SQL backups and
# isolated restoration verification, without unnecessary recommended packages.
RUN apt-get update && \
    apt-get install -y --no-install-recommends default-mysql-client && \
    rm -rf /var/lib/apt/lists/*

# Install dependencies first so this layer is cached between code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Unprivileged runtime user + private report artifact storage & persistent backup mountpoint.
# Docker initializes an empty named volume mounted at /backups with this exact
# ownership (appuser:appuser, UID/GID 10001) and restrictive mode (0750).
RUN useradd --create-home --uid 10001 appuser && \
    mkdir -p /var/lib/codeclan/reports /backups && \
    chown -R appuser:appuser /var/lib/codeclan /backups && \
    chmod 0750 /backups

COPY --chown=appuser:appuser . .

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"

# Production-style default; docker-compose.yml overrides this with --reload for development.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
