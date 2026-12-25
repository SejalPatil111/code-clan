# CODECLAN — PERFORMANCE AND SCALABILITY REPORT

**Audit & Remediation Date:** 2026-12-25  
**Test Hardware:** Windows Development Machine (Docker Desktop / WSL2, 7.63 GiB container memory pool)  
**Target Capacity:** ~1,000 registered students on college department private LAN

> **Important Scope Disclaimer:** Benchmarks below were executed on the local Windows development stack (`runc`, single backend worker). **Do not claim 1,000 simultaneous users or code executions are supported on a single server.** Representative load testing on the actual Ubuntu Linux server with gVisor (`runsc`) enabled is `MANUAL REQUIRED`.

---

## 1. HTTP CONCURRENCY BENCHMARK (LIVE BACKEND + MYSQL)

Endpoint tested: `GET http://127.0.0.1:8000/health` (live `SELECT 1` against MySQL 8.4).

| Concurrency | Total Requests | Wall Time (s) | Requests/sec (RPS) | Avg Latency (ms) | P95 Latency (ms) | P99 Latency (ms) | Error Rate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **10** | 50 | 0.448 | 111.53 | 81.66 | 137.82 | 145.28 | 0.00% |
| **25** | 100 | 0.667 | 149.98 | 149.31 | 202.69 | 212.50 | 0.00% |
| **50** | 150 | 1.309 | 114.63 | 396.63 | 681.42 | 715.33 | 0.00% |
| **100** | 200 | 1.410 | 141.87 | 590.08 | 864.99 | 960.87 | 0.00% |

- **MySQL Connections Observed:** `Threads_connected = 8`, `Max_used_connections = 17`.
- **Redis Clients Observed:** `connected_clients = 2`.

---

## 2. CONCURRENT CODE EXECUTION (GRADER BURST) BENCHMARK

Executed live via `SandboxExecutor.run_single_test` (Python 3.11) plus full live `test_09_concurrent_submissions_and_metrics` (4 concurrent submissions end-to-end):

| Concurrent Runs | Passed | Failed | Wall Time (s) | Throughput (runs/sec) | Avg Latency (ms) | Max Latency (ms) | Leftover Containers |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **4** | 4 | 0 | 2.60 | 1.54 | 2,482.3 | 2,568.1 | 0 |
| **8** | 8 | 0 | 3.92 | 2.04 | 3,528.2 | 3,898.7 | 0 |

- **1,000-Student Bulk CSV Preview Validation:** `0.307 seconds` (zero errors).

---

## 3. PRODUCTION RESOURCE LIMITS & CONNECTION POOL BUDGET (IMPLEMENTED)

Updated in `docker-compose.prod.yml`, `backend/app/database.py`, and `.env.example`:

### Container Resource Limits (`docker-compose.prod.yml`)
| Service | Observed Dev Footprint | Production CPU Limit | Production RAM Limit | Replicas / Workers |
| --- | --- | --- | --- | --- |
| `mysql` | 513.4 MiB | `2.0` | `2G` | 1 (`--max-connections=200`) |
| `redis` | 4.4 MiB | `0.5` | `384M` | 1 (`--maxmemory 256mb`) |
| `docker-socket-proxy` | 56.9 MiB | `0.5` | `256M` | 1 |
| `backend` | 185.3 MiB | `2.0` | `1536M` | 1 container (`--workers 2`) |
| `grader` | 55.9 MiB | `1.0` / replica | `512M` / replica | 2 replicas (scalable to 4) |
| `report-worker` | 26.3 MiB | `1.0` / replica | `768M` / replica | 2 replicas |
| `frontend` (Nginx) | ~20–40 MiB (prod) | `0.5` | `256M` | 1 |

### SQLAlchemy Connection Pool Budget vs. MySQL `max_connections=200`
| Service | `DB_POOL_SIZE` | `DB_MAX_OVERFLOW` | Workers / Replicas | Max Connections |
| --- | --- | --- | --- | --- |
| `backend` | `10` | `15` | `2` uvicorn workers | `50` |
| `grader` | `5` | `5` | `2` replicas | `20` |
| `report-worker` | `3` | `5` | `2` replicas | `16` |
| **Combined Total** | — | — | — | **`86 / 200`** (114 headroom for `mysqldump`, restore drills, and scaling to 4 graders) |

---

## 4. RECOMMENDED SERVER SPECIFICATIONS (~1,000 Registered Students)

- **Minimum:** 8 vCPU (x86_64), 16 GB RAM, 250 GB NVMe SSD, 1 Gbps static LAN (`grader=2`, `uvicorn --workers 2`, `report-worker=2`).
- **Recommended:** 16 cores (x86_64), 32–64 GB RAM, 500 GB–1 TB NVMe SSD, 1 Gbps static LAN (`grader=3..4`, `uvicorn --workers 4`, `report-worker=2`).
- **Pending Production Verification (`MANUAL REQUIRED`):** Run load tests on the Ubuntu Linux host with gVisor `runsc` enabled before large exams.
