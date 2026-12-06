# VeriCall Architecture Documentation

## 1. Architectural Style: Modular Monolith + Independent Workers

VeriCall uses a **modular monolith** Python codebase (`backend/app/` + `src/vericall/`) deployed as independently scalable Docker Compose processes:

1. **API (`uvicorn backend.app.main:app`)**: FastAPI ingestion, query, policy management, replay, simulation, benchmark, and optional gate endpoints.
2. **Outbox Dispatcher (`python -m backend.app.workers.dispatcher_main`)**: Claims pending PostgreSQL `outbox_events` rows using `SELECT ... FOR UPDATE SKIP LOCKED`, publishes to Redis Streams, and marks `published_at` only after Redis acknowledgement.
3. **Verification Workers (`python -m backend.app.workers.worker_main`)**: Consumes Redis Streams via Consumer Groups (`XREADGROUP` + `XAUTOCLAIM`), locks the `Call` row in PostgreSQL, reconstructs the ordered timeline, runs the deterministic invariant engine and optional AI semantic evaluator, persists findings atomically, and calls `XACK` **only after DB commit**.
4. **PostgreSQL 16**: Authoritative source of truth for immutable `call_events`, `outbox_events`, `policy_versions`, `verification_runs`, `findings`, `review_actions`, and `audit_log`.
5. **Redis 7 Streams**: Low-latency message transport and buffering layer (never the sole persistent record).
6. **React + TypeScript Dashboard (`web`)**: Restrained enterprise operations console backed exclusively by real `/api/v1` endpoints.

### Why Modular Monolith Instead of Microservices?
Splitting ingestion, policies, verification, findings, and replay into separate network microservices would add distributed-transaction overhead, schema drift, and local setup fragility without solving a real scaling bottleneck. Keeping domain boundaries inside Python packages while running API, dispatcher, and workers as separate OS processes gives clean separation of failure domains and independent worker scaling with zero premature distributed-system complexity.

## 2. End-to-End Event Pipeline

```mermaid
flowchart LR
    Src["Simulator / JSONL / CSV / Agent"] --> API["FastAPI Ingestion API"]
    API -->|"Single DB Tx"| PG["PostgreSQL: call_events + outbox_events"]
    PG -->|"SKIP LOCKED"| Disp["Outbox Dispatcher"]
    Disp -->|"XADD"| Redis["Redis Streams"]
    Redis -->|"XREADGROUP / XAUTOCLAIM"| Worker["Verification Worker"]
    Worker -->|"Row Lock + Timeline"| Det["Deterministic Invariant Engine"]
    Worker -->|"Optional & Redacted"| AI["AI Semantic Evaluator"]
    Det -->|"Commit first, then XACK"| PG2["PostgreSQL: verification_runs + findings + audit_log"]
    PG2 --> UI["React Enterprise Console"]
```

## 3. Observe Mode vs. Pre-Action Gate Mode

- **Observe Mode (Default)**: VeriCall consumes post-hoc or streaming event traces and records `VIOLATION` or `INCONCLUSIVE` findings. Findings explicitly state "detected" or "flagged" and never claim to have blocked an already-executed external tool.
- **Gate Mode (Opt-In, `POST /api/v1/gate/evaluate`)**: An upstream orchestrator may synchronously query `vericall.gate_adapter` before executing a tool. VeriCall evaluates the deterministic policy subset and returns `allow`, `deny`, or `require_review`, failing closed (`deny`) on protected high-risk tools if policy state is unavailable.

## 4. Replay & Late-Event Revision Flow

```mermaid
sequenceDiagram
    participant Agent
    participant API
    participant PG as PostgreSQL
    participant Worker
    Agent->>API: POST /events (seq=1, seq=3; seq=2 missing)
    API->>PG: Insert call_events + outbox_events
    Worker->>PG: Reconstruct timeline (gap at seq=2)
    Worker->>PG: Persist VerificationRun rev=1 (AUTH-001=INCONCLUSIVE, ORDER-001=VIOLATION)
    Agent->>API: POST /events (late seq=2 authentication_result=verified)
    Worker->>PG: Detect seq=2 fills prior gap -> Create VerificationRun rev=2
    Worker->>PG: Mark rev=1 findings SUPERSEDED; preserve original records & review history
```
