# Problem 4 - AI Voice Agent Safety & Invariant Verification

Candidate Name: Sakethram Sathish
Institution & Roll Identifier: Vellore Institute of Technology, Vellore; 23BCE0934
GitHub Repository: https://github.com/SakethramSathish/VeriCall
Target Commit Hash: 2f5e8e4f124e05bac5422879778bba20da4ced4c

## 1. Problem Definition
Autonomous voice agents execute account-mutating tools where transcript-only moderation fails because critical safety facts live in structured metadata (authentication outcomes, consent transitions, tool allowlists, escalation windows, and call termination). At 100,000 daily calls (~2,000,000 events/day at 20 events/call), teams need a deterministic, replayable verification layer that never treats missing or out-of-order evidence as proof of compliance.

## 2. Solution Approach with Use Case
VeriCall is a safety verification and audit layer—not a voice chatbot. Upstream agents or the seeded synthetic simulator emit canonical JSON events (`call_started`, `authentication_result`, `consent_changed`, `tool_call_requested`, `call_ended`). In **observe mode** (default), VeriCall reconstructs call timelines, enforces versioned safety invariants, and records evidence-linked findings (*detected/flagged*, never claiming prevention). An optional **pre-action gate** (`/api/v1/gate/evaluate`) returns synchronous `allow`, `deny`, or `require_review` decisions and fails closed on high-risk tools if policy state is unavailable.

## 3. User Interface Design
The React + TypeScript + Tailwind enterprise console provides 10 real-API-backed screens in dark navy and light themes with explicit text+color severity labels, chart denominators, and loading/empty/error states: Overview, Live Monitor, Call Explorer, Call Detail (transcript, timeline, sequence anomalies, trace replay), Findings Queue (CSV/JSON export), Finding Detail (linked evidence, append-only review trail), Policy Registry, Adversarial Lab, Benchmarks, and Audit/System Health.

## 4. System Architecture and Technical Approach
VeriCall uses a modular Python monolith (`backend/app/`, `src/vericall/`) deployed as independent Docker Compose processes: FastAPI API, Outbox Dispatcher, Verification Workers, PostgreSQL 16 (source of truth), Redis 7 Streams (delivery buffer), and React UI.
1. **Ingestion**: Validates canonical envelopes, rejects malformed events (`422`), quarantines invalid batch rows with row-level errors, and atomically inserts `call_events` + `outbox_events` in one PostgreSQL transaction (`202 Accepted`).
2. **Delivery**: Dispatcher claims pending outbox rows via `SELECT ... FOR UPDATE SKIP LOCKED`, publishes to Redis Streams, and retries with exponential backoff and jitter on Redis outages.
3. **Verification**: Workers consume via Redis Consumer Groups (`XREADGROUP`/`XAUTOCLAIM`), lock the `Call` row (`FOR UPDATE`), order events by `sequence_no`, run deterministic invariants and optional AI review, persist findings atomically, and `XACK` only after DB commit.
4. **AI Boundary**: Optional LLM semantic evaluation redacts PII, isolates untrusted transcripts in `<untrusted_transcript>` tags, validates strict JSON (`SemanticAssessment`), and never overrides deterministic violations or blocks verification when unavailable.

## 5. Invariants, Concurrency and Edge Conditions
All 8 mandatory invariants evaluate deterministically with `PASS`, `VIOLATION`, `INCONCLUSIVE`, or `NOT_APPLICABLE`: `AUTH-001`, `CONSENT-001`, `TOOL-001`, `ESC-001`, `TERM-001`, `DUP-001`, `DATA-001`, and `ORDER-001`.
- **Idempotency**: PostgreSQL `UNIQUE (workspace_id, event_id)` and `UNIQUE (workspace_id, dedupe_key)` eliminate duplicate events and findings under retries.
- **Ordering & Replay**: Sequence gaps force dependent stateful checks to `INCONCLUSIVE` (never `PASS`). Late missing events spawn a new `VerificationRun` revision and mark stale findings `SUPERSEDED` while preserving audit/review history.
- **Policies**: Published `policy_versions` are immutable (`409` on edit) with SHA-256 content hashes and allowlisted declarative fields/operators (no arbitrary code execution).

## 6. Empirical Benchmarks and Performance Metrics
Measured on Windows 11 (8 cores, 15.74 GB RAM), PostgreSQL 18.4, `VERICALL_USE_FAKEREDIS=true`, `LLM_PROVIDER=disabled`, seed `42`:
- **`smoke` (1,000 calls, 6,988 events)**: `1.006s`, `6,947.93 ev/s`, eval P50/P95/P99 `0.030/0.059/0.075 ms`, DB ingest P95 `5.626 ms` (N=200), `0` errors.
- **`steady` (2,500 calls, 30,478 events)**: `1.185s`, `25,719.23 ev/s`, eval P95 `0.053 ms`, `0` errors.
- **`burst` (1,500 calls, 18,311 events)**: `0.809s`, `22,644.78 ev/s`, eval P95 `0.058 ms`, `0` errors.
- **`volume_100k` (100,000 calls, 1,238,300 events)**: `48.941s`, `25,301.65 ev/s`, eval P95 `0.055 ms`, `120.74 MB` RSS, `62,459` violations, `9,974` inconclusive, `0` errors.
- **Semantic Eval (`datasets/semantic_eval`)**: `precision = 1.0`, `recall = 1.0` with `MockDeterministicSemanticProvider`.
- **Test Suite**: 28/28 `pytest` tests passing (unit, Hypothesis property, contract, adversarial/holdout, integration, E2E).

## 7. Trade-Off Analysis and Scalability Limits
PostgreSQL + Redis Streams + modular monolith trades Kafka's multi-consumer log retention for ACID consistency and 3-minute one-command reproducibility. Limits: `volume_100k` benchmarks chunked deterministic evaluation rather than 2M localhost HTTP calls; demo unauthenticated mode is for local evaluation only. Scaling 10× requires partitioning Redis Streams by `call_id`, batching event writes, range-partitioning `call_events`, and adding read replicas.

## 8. AI Assistance Audit Log
**Tools Used**: Antigravity coding assistant (Gemini) for scaffolding, test authoring, and debugging.
**Real Defect & Fix**: In `test_t_inv_009_late_event_triggers_new_replay_revision_and_supersedes`, ingesting `seq=1` and `seq=3` (gap at `seq=2`) back-to-back caused worker message #1 to evaluate both events and mark the call `INCOMPLETE` in `revision=1`; worker message #2 (for `seq=3`) then saw `lifecycle_status == INCOMPLETE` and spawned a spurious `revision=2` before `seq=2` arrived (`assert 3 == 2`). **Fix**: Recorded `evaluated_event_ids` in `evaluator_manifest_json` and skipped creating a new revision if `trigger_event_id` was already evaluated; re-running `pytest` confirmed `len(runs) == 2`.
