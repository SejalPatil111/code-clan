"""
Standalone Redis-backed background worker for CodeClan academic report generation.

Run locally or in Docker:
    python -m app.services.report_worker

Horizontal scaling:
    docker compose -f docker-compose.prod.yml up -d --scale report-worker=2
"""
from __future__ import annotations

import logging
import os
import signal
import sys
import time

from dotenv import load_dotenv

load_dotenv()

from app.services.report_jobs import (  # noqa: E402
    QUEUE_KEY,
    cleanup_expired_files,
    get_storage_dir,
    process_report_job,
)

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("codeclan.report_worker")

_RUNNING = True


def _handle_stop(signum, _frame):
    global _RUNNING
    logger.info("Received signal %s — finishing current report job and exiting.", signum)
    _RUNNING = False


def run_worker() -> int:
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    redis_url = os.getenv("REDIS_URL", "").strip()
    if not redis_url:
        logger.error("REDIS_URL is not set; report_worker requires Redis.")
        return 1

    import redis

    client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=5)
    # Wait for Redis on startup
    for attempt in range(1, 16):
        try:
            client.ping()
            break
        except Exception as exc:
            logger.warning("Waiting for Redis (%d/15): %s", attempt, exc)
            time.sleep(2)
    else:
        logger.error("Could not connect to Redis at startup.")
        return 1

    logger.info("CodeClan report worker online (queue=%s, storage=%s).", QUEUE_KEY, get_storage_dir())
    last_cleanup = time.time()

    while _RUNNING:
        try:
            item = client.blpop(QUEUE_KEY, timeout=5)
            if item:
                _queue, job_id = item
                logger.info("Processing report job %s", job_id)
                t0 = time.perf_counter()
                process_report_job(job_id)
                elapsed = (time.perf_counter() - t0) * 1000.0
                logger.info("Finished report job %s in %.1f ms", job_id, elapsed)

            if time.time() - last_cleanup >= 300:
                removed = cleanup_expired_files()
                if removed:
                    logger.info("Cleaned up %d expired report file(s).", removed)
                last_cleanup = time.time()
        except Exception as exc:
            logger.exception("Worker loop error: %s", exc)
            time.sleep(2)

    logger.info("Report worker stopped cleanly.")
    return 0


if __name__ == "__main__":
    sys.exit(run_worker())
