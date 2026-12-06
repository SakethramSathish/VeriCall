# VeriCall Database Schema & Relationships

PostgreSQL is the single source of truth. All tenant-owned tables enforce `workspace_id` scoping, UTC `timestamptz` timestamps, bounded JSONB payloads, and explicit foreign keys managed via Alembic (`backend/migrations/`).

## Entity Relationship Diagram

```mermaid
erDiagram
    workspaces ||--o{ users : owns
    workspaces ||--o{ voice_agents : owns
    workspaces ||--o{ calls : owns
    workspaces ||--o{ policy_sets : owns
    voice_agents ||--o{ calls : handles
    calls ||--o{ call_events : contains
    calls ||--o{ verification_runs : evaluated_by
    calls ||--o{ findings : produces
    policy_sets ||--o{ policy_versions : versions
    policy_versions ||--o{ verification_runs : governs
    verification_runs ||--o{ findings : emits
    findings ||--o{ review_actions : audited_by
```

## Immutability & Concurrency Guarantees

| Table | Key Constraints | Immutability / Concurrency Role |
|---|---|---|
| `call_events` | `UNIQUE (workspace_id, event_id)`, `INDEX (call_id, sequence_no)` | Append-only source trace; prevents duplicate logical events under concurrent retries. |
| `outbox_events` | `UNIQUE (workspace_id, aggregate_id, message_type)`, `INDEX (published_at, next_attempt_at)` | Claimed with `SELECT ... FOR UPDATE SKIP LOCKED` by dispatcher. |
| `policy_versions` | `UNIQUE (policy_set_id, version)` | `PUBLISHED` versions are immutable (`409 Conflict` on edit attempts) and carry SHA-256 `content_hash`. |
| `verification_runs` | `UNIQUE (call_id, revision)` | Preserves full revision history across late-event replays and manual policy replays. |
| `findings` | `UNIQUE (workspace_id, dedupe_key)` | Prevents duplicate findings on redelivery; `dedupe_key` includes `workspace_id + call_id + policy_version_id + rule_id + trigger_event_id + revision`. |
| `review_actions` | `INDEX (finding_id, created_at)` | Append-only disposition trail. |
| `audit_log` | `INDEX (workspace_id, target_id, created_at)` | Append-only audit log for every mutating API/worker action with `request_id`. |
| `gate_decisions` | `UNIQUE (workspace_id, idempotency_key)` | Idempotent pre-action gate decisions. |
