# VeriCall — Autonomous Voice Agent Safety & Invariant Verification Platform

VeriCall is a continuous safety verification and audit layer for autonomous voice agents. It ingests structured conversation and tool-execution events, reconstructs sequence-ordered call timelines, evaluates versioned deterministic safety invariants, optionally performs schema-constrained AI semantic review, preserves evidence-linked findings and immutable audit trails, and provides an enterprise React operations console.

> **Core Architectural Principle**: Deterministic safety guarantees are never overridden by probabilistic AI decisions. Observe-mode findings report *detected* violations; prevention occurs only when an upstream orchestrator explicitly invokes the opt-in pre-action gate (`/api/v1/gate/evaluate`).

## Quick Start (One-Command Evaluation)

```bash
make run
```

`make run` builds and starts PostgreSQL 16, Redis 7, Alembic migrations, FastAPI API, Outbox Dispatcher, Verification Worker, and the React Dashboard (`nginx`), waits for `/api/v1/health/ready`, seeds synthetic demo data, runs the smoke scenario pack & smoke benchmark, prints actual measured summary statistics, and opens the dashboard at **`http://localhost:5173`** (API docs at `http://localhost:8000/docs`).

## Developer Commands

| Command | Purpose |
|---|---|
| `make setup` | Install pinned Python (`uv.lock`) and frontend (`package-lock.json`) dependencies; copy `.env.example`. |
| `make run` | Build and start full Docker Compose stack, run migrations, seed demo data, and execute smoke verification. |
| `make test` | Run unit, property-based (Hypothesis), contract, adversarial, integration, and E2E tests (`pytest`). |
| `make lint` | Run `ruff`, `mypy`, and frontend `tsc --noEmit`. |
| `make benchmark` | Run workload benchmarks (`PROFILE=smoke\|steady\|burst\|volume_100k\|fault`). |
| `make reset-demo` | Clear demo workspace data and reseed synthetic traces cleanly. |
| `make down` | Stop Docker Compose stack (preserving volumes unless `-v` is passed). |

## Local Development Without Docker (PostgreSQL + FakeRedis)

If Docker is unavailable on the host:
1. Ensure PostgreSQL 16+ is running and create databases `vericall` and `vericall_test`.
2. Set `VERICALL_USE_FAKEREDIS=true` and `DATABASE_URL=postgresql+psycopg://vericall@localhost:5432/vericall`.
3. Run migrations and seed data:
   ```bash
   uv run alembic -c backend/alembic.ini upgrade head
   uv run python scripts/seed_demo.py --reset
   ```
4. Start API, worker, and frontend:
   ```bash
   uv run uvicorn backend.app.main:app --port 8000
   cd frontend && npm run dev
   ```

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

## Documentation

- [Architecture & Sequence Flows](docs/architecture.md)
- [Database Schema & Immutability](docs/database_schema.md)
- [Deterministic Invariants Specification](docs/invariants.md)
- [REST API Reference (`/api/v1`)](docs/api_reference.md)
- [Technical Defence Q&A](docs/interview_prep.md)
- [5-Minute Demo Script](docs/demo_script.md)
- [Yubi Submission Summary (<= 800 words)](SUBMISSION.md)
