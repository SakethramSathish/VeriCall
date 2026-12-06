# VeriCall REST API Reference (`/api/v1`)

All endpoints return a consistent envelope containing `request_id`, `status`, `data`, and `errors`. Error responses return `request_id`, `status: "error"`, and `error: {code, message, field_errors}`. All resources are strictly scoped to the caller's authenticated `workspace_id`; cross-workspace lookups return `404`.

| Method | Path | Status | Purpose |
|---|---|---|---|
| `POST` | `/api/v1/auth/login` | `200` | Exchange user email/password for short-lived JWT. |
| `POST` | `/api/v1/events` | `202` | Ingest single canonical event + outbox record atomically; idempotent on `event_id`. |
| `POST` | `/api/v1/events/batch` | `202`/`422` | Batch ingest events; quarantines invalid rows with row-level error details. |
| `POST` | `/api/v1/uploads/traces` | `202`/`422` | Multipart upload of `.jsonl`, `.ndjson`, `.json`, or `.csv` traces with row errors. |
| `GET` | `/api/v1/events/recent` | `200` | Recent events stream for Live Monitor (`SCR-02`). |
| `POST` | `/api/v1/simulations` | `202` | Start seeded synthetic call generation job. |
| `GET` | `/api/v1/simulations/{id}` | `200` | Poll simulation progress and counts. |
| `GET` | `/api/v1/calls` | `200` | Paginated, sortable, filterable call list (`SCR-03`). |
| `GET` | `/api/v1/calls/{call_id}` | `200`/`404` | Call state, verification runs, and findings (`SCR-04`). |
| `GET` | `/api/v1/calls/{call_id}/timeline` | `200`/`404` | Sequence-ordered events, anomalies, and rule outcomes. |
| `POST` | `/api/v1/calls/{call_id}/replays` | `202`/`404` | Replay call trace under explicit policy/engine version; creates new revision. |
| `GET` | `/api/v1/findings` | `200` | Filter findings by severity, rule, source, status, call, or search (`SCR-05`). |
| `GET` | `/api/v1/findings/export` | `200` | Export filtered findings as CSV or JSON with policy & run metadata. |
| `GET` | `/api/v1/findings/{finding_id}` | `200`/`404` | Finding detail, evidence events, policy version, and review history (`SCR-06`). |
| `PATCH` | `/api/v1/findings/{finding_id}/review` | `200`/`409` | Assign reviewer disposition + note (append-only `review_actions` & `audit_log`). |
| `GET` | `/api/v1/policies` | `200` | List policy sets and immutable/draft versions (`SCR-07`). |
| `POST` | `/api/v1/policies` | `201`/`409` | Create new draft policy version. |
| `PATCH` | `/api/v1/policies/{id}` | `200`/`409` | Edit draft policy; returns `409 Conflict` if `PUBLISHED` or `RETIRED`. |
| `POST` | `/api/v1/policies/{id}/validate` | `200` | Validate declarative schema and run regression fixtures. |
| `POST` | `/api/v1/policies/{id}/publish` | `200`/`409` | Publish immutable version with SHA-256 content hash. |
| `POST` | `/api/v1/policies/{id}/retire` | `200` | Retire an active policy version. |
| `GET` | `/api/v1/adversarial/catalogue` | `200` | Retrieve adversarial scenario definitions (`SCR-08`). |
| `POST` | `/api/v1/adversarial/run` | `200` | Execute seeded adversarial suite and return regression summary. |
| `GET` | `/api/v1/benchmarks` | `200` | List available workload profiles and recorded runs (`SCR-09`). |
| `POST` | `/api/v1/benchmarks` | `202` | Start workload benchmark (`smoke`, `steady`, `burst`, `volume_100k`, `fault`). |
| `GET` | `/api/v1/benchmarks/{id}` | `200` | Retrieve benchmark status and measured percentiles/throughput. |
| `POST` | `/api/v1/gate/evaluate` | `200` | Opt-in synchronous pre-action gate returning `allow`/`deny`/`require_review`. |
| `GET` | `/api/v1/dashboard/overview` | `200` | Aggregated KPIs, time-series buckets, and recent incidents (`SCR-01`). |
| `GET` | `/api/v1/audit` | `200` | Audit log, review actions, failed batches, and dead-letter queue (`SCR-10`). |
| `GET` | `/api/v1/health/live` | `200` | Process liveness probe. |
| `GET` | `/api/v1/health/ready` | `200`/`503` | PostgreSQL, Redis, dispatcher, worker, and LLM provider status. |
| `GET` | `/api/v1/metrics` | `200` | Prometheus metrics exposition. |
