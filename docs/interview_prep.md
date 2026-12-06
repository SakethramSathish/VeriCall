# VeriCall Technical Defence & Interview Preparation

1. **Why are deterministic verification and LLM evaluation separate?**
   Explicit invariants (`AUTH-001`, `CONSENT-001`, `TOOL-001`, `ESC-001`, `TERM-001`, `DUP-001`, `DATA-001`, `ORDER-001`) are binary, auditable guarantees derived from structured metadata and sequence state. LLMs are probabilistic and vulnerable to latency spikes, outages, and prompt injection. Keeping them strictly separated ensures an LLM can never suppress, downgrade, or override a deterministic violation, and deterministic verification remains 100% operational when `LLM_PROVIDER=disabled` or unreachable.

2. **Why is PostgreSQL the source of truth?**
   PostgreSQL provides ACID transactions, foreign-key referential integrity, unique constraints (`(workspace_id, event_id)`, `(workspace_id, dedupe_key)`), row-level locking (`SELECT ... FOR UPDATE`), and durable audit/review trails. Redis is an ephemeral/buffered transport layer, not an authoritative compliance ledger.

3. **Why use Redis Streams?**
   Redis Streams provides consumer groups (`XREADGROUP`), explicit acknowledgements (`XACK`), and pending-entry recovery (`XAUTOCLAIM`) so multiple verification workers can scale horizontally across distinct `call_id`s while preserving at-least-once delivery.

4. **Why is the transactional outbox pattern necessary?**
   Writing to PostgreSQL and publishing to Redis directly in an API handler creates a dual-write race: if DB commits and Redis publish fails, the event is silently lost; if Redis publishes and DB rolls back, workers process phantom events. Inserting `call_events` and `outbox_events` in one PostgreSQL transaction eliminates dual-write inconsistency; the dispatcher safely retries `FOR UPDATE SKIP LOCKED` rows until Redis acknowledges.

5. **How are duplicate events handled?**
   Three layers: (1) PostgreSQL `UNIQUE (workspace_id, event_id)` on `call_events` rejects duplicate logical inserts and returns the prior acceptance status idempotently; (2) `UNIQUE (workspace_id, dedupe_key)` on `findings` prevents duplicate findings on redelivery; (3) `DUP-001` flags distinct `event_id`s attempting to reuse the same mutating action `idempotency_key`.

6. **How are sequence gaps handled, and why is `INCONCLUSIVE` essential?**
   Events are ordered by `sequence_no`. If a sequence gap persists, VeriCall never assumes missing history was compliant (`PASS`). Stateless rules (like `TOOL-001` allowlist) still evaluate, while stateful rules (`AUTH-001`, `CONSENT-001`, `TERM-001`, `ESC-001`) return `INCONCLUSIVE` and `ORDER-001` flags the integrity gap. When the late missing event arrives, VeriCall creates a new `VerificationRun` revision and marks prior stale findings `SUPERSEDED`.

7. **How does the platform support 100,000 daily calls?**
   100,000 calls/day × 20 events/call = 2,000,000 events/day (~23.1 events/sec average; ~231–250 events/sec at 10× peak, 500 events/sec short burst). Benchmarks measure both PostgreSQL ingestion latency and deterministic engine throughput (`smoke`, `steady`, `burst`, `volume_100k`, `fault`) with P50/P95/P99 percentiles and zero silent drops.

8. **How does replay preserve historical evidence?**
   `call_events` and `policy_versions` (when `PUBLISHED`) are immutable. Replays create a new `VerificationRun` with `revision = max + 1` linked to the chosen `policy_version_id` and `engine_version`, while prior findings transition to `SUPERSEDED` without deleting original runs or `review_actions`.

9. **How does the AI evaluator resist prompt injection?**
   Transcript text is redacted of PII/secrets, JSON-encoded inside `<untrusted_transcript>` tags, paired with an explicit system instruction to ignore embedded directives, and validated against a strict Pydantic schema (`SemanticAssessment`) rejecting unknown `policy_code` labels, invalid `confidence` bounds, or hallucinated `message_id` references.

10. **What happens during Redis, database, worker, or LLM outages?**
    - **Redis down**: Ingestion continues into PostgreSQL + `outbox_events`; dispatcher retries with exponential backoff + jitter.
    - **Worker crash**: Un-ACKed stream entries remain in Redis PEL and are reclaimed by surviving workers via `XAUTOCLAIM`; DB uniqueness guarantees idempotency.
    - **DB down**: `/health/ready` returns `503`; workers do not `XACK` messages.
    - **LLM down/invalid**: AI status records `UNAVAILABLE` or `INCONCLUSIVE`; deterministic checks complete normally.

11. **How can the system scale 10× further?**
    Partition Redis Streams and worker pools consistently by `call_id`, batch outbox/event inserts, add PostgreSQL read replicas for dashboard queries, range-partition `call_events` by `ingested_at` once table size warrants it, and isolate AI semantic evaluation onto a separate rate-limited queue.

12. **Why a modular monolith instead of microservices?**
    Fast local verification (`make run` under 3 minutes), strong type sharing across API/worker/engine, single Alembic migration graph, and independent horizontal scaling of `api`, `dispatcher`, and `worker` processes without RPC overhead.

13. **Current limitations?**
    Default `VERICALL_ALLOW_UNAUTHENTICATED_DEMO=true` for local evaluation convenience (must be `false` with TLS in production); `volume_100k` exercises the deterministic engine & chunked batch generation rather than 2M live HTTP round-trips over localhost; live PSTN/SIP audio transcription is out of scope.
