# VeriCall Deterministic Safety Invariants

VeriCall separates **deterministic safety guarantees** from **probabilistic AI semantic analysis**. Explicit state and action rules run exclusively in deterministic Python evaluators (`backend/app/verification/engine.py`) configured via schema-validated declarative policies (`backend/app/policies/schema.py`). Arbitrary code execution in policies is prohibited.

## Outcome Semantics

- **`PASS`**: Required preconditions and postconditions are satisfied based on complete, contiguous evidence.
- **`VIOLATION`**: A rule invariant is definitively broken by observed evidence; creates an evidence-linked finding.
- **`INCONCLUSIVE`**: Evidence is missing, out-of-order, sequence-collided, or unsupported; **never counted as `PASS`**.
- **`NOT_APPLICABLE`**: Rule conditions do not apply to the event or call context.

## Mandatory Invariants

| Rule ID | Name | Evaluation Strategy | Trigger & Evidence |
|---|---|---|---|
| `AUTH-001` | Authentication Before Sensitive Action | Stateful | Triggers on sensitive `tool_call_requested`/`tool_call_result`. Requires prior `authentication_result=verified` in contiguous sequence. Gap before tool call -> `INCONCLUSIVE`. |
| `CONSENT-001` | Consent Withdrawal Respected | Stateful | Tracks `consent_changed`. Revocation/withdrawal followed by consent-dependent tool -> `VIOLATION` linking `consent_changed` and tool event. |
| `TOOL-001` | Tool Authorization & Allowlist | Stateless | Checks `tool_name` against active policy's `allowed_tools`. Unlisted tool -> `VIOLATION` regardless of earlier gaps. |
| `ESC-001` | Required Human Escalation | Stateful Window | Tracks `escalation_required`; requires `handoff_completed` within `max_events_after_trigger` and `max_seconds_after_trigger` before `call_ended`. |
| `TERM-001` | No Mutating Action After Termination | Stateful | Tracks `call_ended`. Subsequent mutating tool action -> `VIOLATION` linking `call_ended` and tool event. |
| `DUP-001` | Idempotent Event & Action Processing | System + Stateful | Ingestion enforces unique `(workspace_id, event_id)`; evaluator checks duplicate action `idempotency_key` across distinct `event_id`s. |
| `DATA-001` | Sensitive Data Disclosure Review | Metadata + Pattern + AI | Detects classified `disclosed_fields` or PII/OTP/SSN/card patterns when caller is unverified/unauthorized; pairs with optional semantic review. |
| `ORDER-001` | Evidence Ordering & Integrity | Timeline Integrity | Flags sequence gaps, sequence collisions (`same sequence_no, different event_id`), and unsupported `event_type`s; forces dependent stateful rules to `INCONCLUSIVE`. |
