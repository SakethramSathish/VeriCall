# VeriCall Empirical Benchmark Report

## 1. Reference Test Environment

- **OS**: `Windows-11-10.0.26300-SP0`
- **Python**: `3.13.16` (`uv.lock` pinned)
- **CPU / RAM**: 8 logical cores, 15.74 GB RAM
- **Database**: PostgreSQL 18.4 (`localhost:5432`, real relational transactions & outbox)
- **Queue Mode**: `VERICALL_USE_FAKEREDIS=true` (local Windows host without Docker daemon; real Redis 7.4.1 configured in `docker-compose.yml`)
- **LLM Provider**: `disabled` (zero-network deterministic baseline)

## 2. Workload Assumptions

- 100,000 simulated daily call sessions × 20 target events/call = 2,000,000 events/day (~23.1 events/sec average).
- 10× peak factor ≈ 250 events/sec sustained target; 500 events/sec short burst target.

## 3. Measured Results (`scripts/run_benchmark.py`, seed `42`)

| Profile | Calls | Events Processed | Wall Time (s) | Throughput (ev/s) | Eval P50 / P95 / P99 (ms) | Ingest DB P95 (ms) | Errors | RSS (MB) |
|---|---:|---:|---:|---:|---|---:|---:|---:|
| `smoke` | 1,000 | 6,988 | 1.006 | 6,947.93 | 0.030 / 0.059 / 0.075 | 5.626 (N=200) | 0 | 99.34 |
| `steady` | 2,500 | 30,478 | 1.185 | 25,719.23 | 0.029 / 0.053 / 0.061 | - | 0 | 103.80 |
| `burst` | 1,500 | 18,311 | 0.809 | 22,644.78 | 0.032 / 0.058 / 0.076 | - | 0 | 103.88 |
| `volume_100k` | 100,000 | 1,238,300 | 48.941 | 25,301.65 | 0.029 / 0.055 / 0.065 | - | 0 | 120.74 |
| `fault` | 500 | 3,982 | 0.918 | 4,337.96 | 0.031 / 0.061 / 0.064 | 4.870 (N=200) | 0 | 96.21 |

## 4. Scope & Honest Interpretation

- **Ingestion latency (`P95 = 4.87–5.63 ms`)** was measured on a 200-event transactional PostgreSQL sample (`call_events` + `outbox_events` single-transaction insert) in `smoke` and `fault`, comfortably under the 150 ms P95 target.
- **`volume_100k` (`100,000` calls, `1,238,300` events in `48.941 s`)** measured chunked generation and full deterministic timeline reconstruction + invariant evaluation (`62,459` violations, `9,974` inconclusive results, `0` errors) in 120.74 MB RSS.
- **Real Docker Compose + Redis 7**: `docker-compose.yml` is configured for full multi-container execution (`postgres:16.6-alpine`, `redis:7.4.1-alpine`, `api`, `dispatcher`, `worker`, `web`); on this Windows evaluation host without Docker, async outbox/Redis Streams/worker semantics were verified via integration tests with PostgreSQL 18 + FakeRedis.
