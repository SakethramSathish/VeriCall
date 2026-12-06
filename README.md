# VeriCall — Autonomous Voice Agent Safety & Invariant Verification Platform

[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-0D9488.svg)](pyproject.toml)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-0D9488.svg)](backend/app/main.py)
[![React + TypeScript](https://img.shields.io/badge/React-18%20%7C%20TypeScript-0D9488.svg)](frontend/package.json)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Source%20of%20Truth-336791.svg)](backend/app/db/models.py)
[![Redis Streams](https://img.shields.io/badge/Redis-Streams%20Buffer-DC382D.svg)](backend/app/workers/worker.py)

**VeriCall** is a continuous safety verification and audit platform for autonomous voice agents—not a voice chatbot. It ingests structured conversation and tool-execution events, reconstructs sequence-ordered call timelines, enforces versioned deterministic safety invariants, optionally performs schema-constrained AI semantic review, preserves evidence-linked findings and immutable audit trails, and exposes an enterprise React operations console.

> **Core Architectural Principle**: Deterministic safety guarantees are never overridden by probabilistic AI decisions. Observe-mode findings report *detected* violations; pre-action prevention occurs only when an upstream orchestrator explicitly invokes the opt-in gate adapter (`/api/v1/gate/evaluate`).

---

## System Architecture

VeriCall uses a **modular monolith** Python backend deployed as independently scalable Docker Compose processes (`api`, `dispatcher`, `worker`, `web`, `postgres`, `redis`). PostgreSQL is the authoritative source of truth; Redis Streams serves strictly as the message transport and buffering layer.

```mermaid
flowchart TB
    subgraph Inputs["Upstream Event Sources"]
        Sim["Seeded Synthetic Simulator"]
        Upload["JSONL / JSON / CSV Trace Upload"]
        Ext["External Voice Agent Adapter"]
    end

    subgraph Ingestion["API & Durable Ingestion (PostgreSQL Transaction)"]
        API["FastAPI Ingestion API (/api/v1/events, /uploads/traces)"]
        PG_In[("PostgreSQL: call_events + outbox_events")]
    end

    subgraph Async["Reliable Event Delivery & Workers"]
        Disp["Outbox Dispatcher (SELECT FOR UPDATE SKIP LOCKED)"]
        Redis[("Redis Streams + Consumer Group + DLQ")]
        Worker["Verification Worker (Row Lock -> Commit -> XACK)"]
    end

    subgraph Core["Verification & Policy Engine"]
        Order["Timeline Reconstructor (sequence_no + Gap Detection)"]
        Det["Deterministic Invariant Engine (AUTH, CONSENT, TOOL, ESC, TERM, DUP, DATA, ORDER)"]
        AI["Optional AI Semantic Evaluator (PII Redaction + Untrusted Wrapper)"]
    end

    subgraph Storage["Immutable Audit & Operations Surface"]
        PG_Out[("PostgreSQL: verification_runs + findings + review_actions + audit_log")]
        Query["FastAPI Query, Replay, Policy & Gate APIs"]
        UI["React + TypeScript Enterprise Console (10 Screens)"]
    end

    Sim --> API
    Upload --> API
    Ext --> API
    API -->|"Single ACID Tx (202 Accepted)"| PG_In
    PG_In -->|"Unsent Outbox Rows"| Disp
    Disp -->|"XADD (Backoff + Jitter on Outage)"| Redis
    Redis -->|"XREADGROUP / XAUTOCLAIM"| Worker
    Worker --> Order
    Order --> Det
    Order -.->|"Optional / Non-Blocking"| AI
    Det -->|"Commit Findings First, Then XACK"| PG_Out
    AI -.->|"Advisory Only"| PG_Out
    PG_Out --> Query
    Query --> UI
```

### Ordering, `INCONCLUSIVE` Safety & Replay Revision Flow

Missing or out-of-order events are **never** treated as proof of compliance. Dependent stateful invariants evaluate to `INCONCLUSIVE`, and late arriving events trigger a new `VerificationRun` revision while marking stale findings `SUPERSEDED` without deleting historical records or review trails.

```mermaid
sequenceDiagram
    participant Agent as Upstream Voice Agent
    participant API as FastAPI Ingestion API
    participant PG as PostgreSQL (Source of Truth)
    participant Worker as Verification Worker

    Agent->>API: POST /api/v1/events (seq=1 call_started, seq=3 tool_call_requested)
    API->>PG: Tx: Insert call_events + outbox_events (202 Accepted)
    Worker->>PG: Lock Call row -> Reconstruct timeline (detects missing seq=2)
    Worker->>PG: Save VerificationRun rev=1 (AUTH-001=INCONCLUSIVE, ORDER-001=VIOLATION)
    Agent->>API: POST /api/v1/events (late seq=2 authentication_result=verified)
    Worker->>PG: Detect seq=2 fills prior gap -> Create VerificationRun rev=2
    Worker->>PG: Mark rev=1 findings SUPERSEDED; preserve original history & reviews
```

---

## Core Engineering Capabilities

- **Structured & Quarantine-Safe Ingestion**: Single-event (`POST /api/v1/events`), batch (`POST /api/v1/events/batch`), and multipart `.jsonl`/`.json`/`.csv` upload (`POST /api/v1/uploads/traces`) with strict Pydantic envelope validation, `422` field-level error reporting, `UNSUPPORTED` quarantine for unknown `event_type`s, and DB-level `(workspace_id, event_id)` deduplication.
- **Deterministic Invariant Engine**: Evaluates 8 mandatory invariants with `PASS`, `VIOLATION`, `INCONCLUSIVE`, and `NOT_APPLICABLE` outcomes, linking every finding to its `policy_version_id`, `verification_run_id`, `trigger_event_id`, and `evidence_event_ids`.
- **Declarative, Immutable Policy Registry**: Schema-validated YAML/JSON rules restricted to allowlisted fields and operators (zero `eval`/`exec` or arbitrary expressions). Published policy versions carry a SHA-256 `content_hash` and reject edits with `409 Conflict`.
- **Optional AI Semantic Evaluator**: Redacts PII/secrets before transmission, isolates transcript text inside `<untrusted_transcript>` tags against prompt injection, enforces strict JSON schema output (`SemanticAssessment`), and degrades gracefully (`DISABLED`/`UNAVAILABLE`) without ever blocking deterministic checks.
- **Enterprise Operations Console (React + Tailwind + Recharts)**: 10 screens (`Overview`, `Live Monitor`, `Calls`, `Call Detail + Replay`, `Findings`, `Finding Detail + Review`, `Policies`, `Adversarial Lab`, `Benchmarks`, `Audit & System Health`) in dark navy and neutral light themes, backed exclusively by `/api/v1`.

---

## Quick Start (One-Command Evaluation)

```bash
make run
```

`make run` builds and starts PostgreSQL 16, Redis 7, Alembic migrations, FastAPI API, Outbox Dispatcher, Verification Worker, and the React Dashboard (`nginx`), waits for `/api/v1/health/ready`, seeds synthetic demo data, processes the smoke scenario pack, executes the smoke benchmark, prints actual measured summary counts, and exposes:

- **Dashboard UI**: `http://localhost:5173`
- **API & OpenAPI Docs**: `http://localhost:8000/docs`

### Developer Commands

| Command | Purpose |
|---|---|
| `make setup` | Install pinned Python (`uv.lock`) and frontend (`package-lock.json`) dependencies; copy `.env.example`. |
| `make run` | Build and start full Docker Compose stack, run migrations, seed demo data, and execute smoke verification. |
| `make test` | Run unit, property-based (Hypothesis), contract, adversarial, integration, and E2E tests (`pytest`). |
| `make lint` | Run `ruff`, `mypy`, and frontend `tsc --noEmit`. |
| `make benchmark` | Run workload benchmarks (`PROFILE=smoke\|steady\|burst\|volume_100k\|fault`). |
| `make reset-demo` | Clear demo workspace data and reseed synthetic traces cleanly. |
| `make down` | Stop Docker Compose stack (preserving volumes unless `-v` is passed). |

### Local Development Without Docker (PostgreSQL + FakeRedis)

If Docker is unavailable on the host:
1. Ensure PostgreSQL 16+ is running and create databases `vericall` and `vericall_test`.
2. Set `VERICALL_USE_FAKEREDIS=true` and `DATABASE_URL=postgresql+psycopg://vericall@localhost:5432/vericall`.
3. Run migrations and seed synthetic data:
   ```bash
   uv run alembic -c backend/alembic.ini upgrade head
   uv run python scripts/seed_demo.py --reset
   ```
4. Start the API and frontend dev server:
   ```bash
   uv run uvicorn backend.app.main:app --port 8000
   cd frontend && npm run dev
   ```

---

## Mandatory Invariants & Traceability

| Rule ID | Invariant | Implementation | Verification Tests |
|---|---|---|---|
| `AUTH-001` | Authentication before sensitive action | [`engine.py`](backend/app/verification/engine.py) | `T-INV-001`, `T-INV-002`, `test_missing_prior_event_never_produces_unsafe_pass_on_auth` |
| `CONSENT-001` | Consent withdrawal respected | [`engine.py`](backend/app/verification/engine.py) | `T-INV-003` |
| `TOOL-001` | Tool authorization & allowlist | [`engine.py`](backend/app/verification/engine.py) | `T-INV-004` |
| `ESC-001` | Required human escalation | [`engine.py`](backend/app/verification/engine.py) | `T-INV-005`, `holdout_03_valid_escalation` |
| `TERM-001` | No mutating action after termination | [`engine.py`](backend/app/verification/engine.py) | `T-INV-006` |
| `DUP-001` | Idempotent event & action processing | [`ingestion/service.py`](backend/app/ingestion/service.py), [`engine.py`](backend/app/verification/engine.py) | `T-INV-007`, `test_dup_001_duplicate_action_idempotency_key_across_distinct_events` |
| `DATA-001` | Sensitive data disclosure review | [`engine.py`](backend/app/verification/engine.py), [`evaluator.py`](backend/app/semantic/evaluator.py) | `test_data_001_unverified_sensitive_disclosure_violates_data_001` |
| `ORDER-001` | Evidence ordering & integrity (`INCONCLUSIVE` on gaps) | [`ordering.py`](backend/app/verification/ordering.py), [`engine.py`](backend/app/verification/engine.py) | `T-INV-008`, `T-INV-009`, Hypothesis permutation tests |

---

## Empirical Benchmarks (Measured)

Measured on Windows 11 (8 cores, 15.74 GB RAM), PostgreSQL 18.4, `VERICALL_USE_FAKEREDIS=true`, `LLM_PROVIDER=disabled`, seed `42` (full details in [docs/benchmarks.md](docs/benchmarks.md)):

| Profile | Calls | Events Processed | Wall Time (s) | Throughput (ev/s) | Eval P95 (ms) | Ingest DB P95 (ms) | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|
| `smoke` | 1,000 | 6,988 | 1.006 | 6,947.93 | 0.059 | 5.626 (N=200) | 0 |
| `steady` | 2,500 | 30,478 | 1.185 | 25,719.23 | 0.053 | - | 0 |
| `burst` | 1,500 | 18,311 | 0.809 | 22,644.78 | 0.058 | - | 0 |
| `volume_100k` | 100,000 | 1,238,300 | 48.941 | 25,301.65 | 0.055 | - | 0 |
| `fault` | 500 | 3,982 | 0.918 | 4,337.96 | 0.061 | 4.870 (N=200) | 0 |

---

## Repository Structure

```text
vericall/
├── README.md                 # Architecture, quick start & traceability
├── SUBMISSION.md             # Concise 8-section evaluation summary (<= 800 words)
├── Dockerfile                # Pinned Python 3.12 container image
├── docker-compose.yml        # Postgres, Redis, migrate, api, dispatcher, worker, web
├── Makefile                  # setup, run, test, lint, benchmark, reset-demo, down
├── pyproject.toml / uv.lock  # Pinned Python dependencies & tool config
├── src/vericall/             # Top-level CLI & opt-in pre-action gate adapter
├── backend/
│   ├── app/                  # Modular monolith (api, core, domain, ingestion, policies,
│   │                         # verification, semantic, findings, workers, simulator, benchmarks)
│   └── migrations/           # Alembic PostgreSQL migrations
├── frontend/                 # React + TypeScript + Tailwind + Recharts enterprise console
├── tests/                    # unit, property, contract, adversarial, integration, e2e
├── datasets/                 # sample traces, holdout scenarios, labelled semantic set
├── scripts/                  # seed_demo.py, smoke_demo.py, run_benchmark.py
└── docs/                     # architecture, database_schema, invariants, api_reference,
                              # benchmarks, interview_prep, demo_script
```

## Documentation

- [Architecture & Sequence Flows](docs/architecture.md)
- [Database Schema & Immutability](docs/database_schema.md)
- [Deterministic Invariants Specification](docs/invariants.md)
- [REST API Reference (`/api/v1`)](docs/api_reference.md)
- [Empirical Benchmark Report](docs/benchmarks.md)
- [Technical Defence Q&A](docs/interview_prep.md)
- [5-Minute Demo Script](docs/demo_script.md)
- [Submission Summary](SUBMISSION.md)
