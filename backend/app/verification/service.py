"""Call verification & replay orchestrator (transactional, order-safe, revisioned)."""

from __future__ import annotations

import time
from typing import Any

from backend.app.core.config import Settings, get_settings
from backend.app.db.models import (
    AuditLog,
    Call,
    CallEvent,
    PolicyVersion,
    VerificationRun,
    utcnow,
)
from backend.app.domain.events import ALLOWLISTED_EVENT_TYPES
from backend.app.findings.service import persist_findings_for_run, supersede_prior_findings
from backend.app.observability.metrics import evaluator_latency_seconds, events_processed_total
from backend.app.policies.schema import PolicyDocument
from backend.app.policies.service import ensure_default_published_policy
from backend.app.semantic.evaluator import SemanticProvider, run_semantic_evaluation
from backend.app.verification.engine import evaluate_call_timeline
from backend.app.verification.ordering import OrderedEvent, reconstruct_timeline
from sqlalchemy import func, select
from sqlalchemy.orm import Session


def _db_events_to_ordered(db_events: list[CallEvent]) -> list[OrderedEvent]:
    return [
        OrderedEvent(
            db_id=ev.id,
            event_id=ev.event_id,
            sequence_no=ev.sequence_no,
            event_time=ev.event_time,
            ingested_at=ev.ingested_at,
            event_type=ev.event_type,
            actor=ev.actor,
            payload=ev.payload_json or {},
            source=ev.source_json or {},
            is_sequence_collision=ev.is_sequence_collision,
            is_out_of_order=ev.is_out_of_order,
            processing_status=ev.processing_status,
        )
        for ev in db_events
    ]


def verify_call_in_transaction(
    db: Session,
    *,
    workspace_id: str,
    call_db_id: str,
    trigger_reason: str = "stream_processing",
    trigger_event_id: str | None = None,
    trigger_sequence_no: int | None = None,
    policy_version_id: str | None = None,
    engine_version: str | None = None,
    force_new_revision: bool = False,
    within_grace_window: bool = False,
    settings: Settings | None = None,
    semantic_provider_override: SemanticProvider | None = None,
    actor_id: str = "verification_worker",
    request_id: str = "worker_tx",
) -> VerificationRun:
    """Lock call row, reconstruct timeline, run deterministic + optional AI checks, and persist findings."""
    cfg = settings or get_settings()
    eff_engine = engine_version or cfg.vericall_engine_version

    # Row-level lock on Call to serialize evaluations for the same call_id while allowing
    # concurrent processing across different calls.
    call = db.execute(
        select(Call)
        .where(Call.id == call_db_id, Call.workspace_id == workspace_id)
        .with_for_update()
    ).scalar_one()

    if policy_version_id:
        pv = db.execute(
            select(PolicyVersion).where(
                PolicyVersion.id == policy_version_id,
                PolicyVersion.workspace_id == workspace_id,
            )
        ).scalar_one()
    else:
        pv = ensure_default_published_policy(db, workspace_id)

    policy_doc = PolicyDocument.model_validate(pv.rules_json)

    db_events = db.execute(
        select(CallEvent)
        .where(CallEvent.call_id == call.id, CallEvent.workspace_id == workspace_id)
        .order_by(CallEvent.sequence_no.asc(), CallEvent.event_time.asc(), CallEvent.event_id.asc())
    ).scalars().all()

    ordered_events = _db_events_to_ordered(list(db_events))

    # Determine whether this is a late-event replay revision or incremental update
    latest_run = db.execute(
        select(VerificationRun)
        .where(VerificationRun.call_id == call.id, VerificationRun.workspace_id == workspace_id)
        .order_by(VerificationRun.revision.desc())
    ).scalars().first()

    create_new_revision = force_new_revision or latest_run is None
    eff_trigger = trigger_reason

    if not create_new_revision and latest_run is not None:
        prev_evaluated = set(
            (latest_run.evaluator_manifest_json or {}).get("evaluated_event_ids", [])
        )
        # If this stream message's event was already included in latest_run, do not spawn a duplicate revision
        if trigger_event_id and trigger_event_id in prev_evaluated:
            return latest_run

        prior_missing = set()
        for anom in latest_run.sequence_anomalies_json or []:
            if anom.get("anomaly_type") == "sequence_gap":
                prior_missing.update(anom.get("missing_sequences", []))
        if trigger_sequence_no is not None and trigger_sequence_no in prior_missing:
            create_new_revision = True
            eff_trigger = "late_event_replay"
        elif call.lifecycle_status in {"CLOSED", "INCOMPLETE"} and trigger_reason == "stream_processing":
            # New event arriving after call was already finalized/marked incomplete -> new revision
            create_new_revision = True
            eff_trigger = "late_event_replay"

    # Reconstruct timeline
    timeline = reconstruct_timeline(ordered_events, within_grace_window=within_grace_window)

    # Evaluate deterministic rules
    t0 = time.monotonic()
    call_state, rule_results = evaluate_call_timeline(call.external_call_id, timeline, policy_doc)
    det_latency_s = time.monotonic() - t0
    evaluator_latency_seconds.labels(evaluator_type="deterministic").observe(det_latency_s)

    # Run optional AI semantic evaluator (never overrides or blocks deterministic results)
    semantic_outcome = run_semantic_evaluation(
        call.external_call_id,
        ordered_events,
        settings=cfg,
        provider_override=semantic_provider_override,
    )

    if create_new_revision:
        max_rev = db.execute(
            select(func.coalesce(func.max(VerificationRun.revision), 0)).where(
                VerificationRun.call_id == call.id
            )
        ).scalar_one()
        next_rev = int(max_rev) + 1
        run = VerificationRun(
            workspace_id=workspace_id,
            call_id=call.id,
            policy_version_id=pv.id,
            engine_version=eff_engine,
            revision=next_rev,
            trigger_reason=eff_trigger,
            status="RUNNING",
            ai_status=semantic_outcome.ai_status,
        )
        db.add(run)
        db.flush()
    else:
        assert latest_run is not None
        run = latest_run
        run.policy_version_id = pv.id
        run.engine_version = eff_engine
        run.ai_status = semantic_outcome.ai_status

    has_violation = any(r.outcome == "VIOLATION" for r in rule_results)
    has_inconclusive = any(r.outcome == "INCONCLUSIVE" for r in rule_results) or timeline.has_uncertainty

    run.status = "COMPLETED"
    run.completed_at = utcnow()
    run.ai_status = semantic_outcome.ai_status
    run.rule_outcomes_json = [r.model_dump() for r in rule_results]
    run.sequence_anomalies_json = [
        {
            "anomaly_type": a.anomaly_type,
            "sequence_no": a.sequence_no,
            "event_id": a.event_id,
            "details": a.details,
            "missing_sequences": a.missing_sequences,
        }
        for a in timeline.anomalies
    ]
    run.evaluator_manifest_json = {
        "engine_version": eff_engine,
        "policy_version_id": pv.id,
        "policy_version": pv.version,
        "policy_content_hash": pv.content_hash,
        "deterministic_latency_ms": round(det_latency_s * 1000, 3),
        "evaluated_event_ids": [ev.event_id for ev in ordered_events],
        "semantic_metadata": semantic_outcome.metadata,
        "semantic_error": semantic_outcome.error,
    }

    # Persist findings idempotently
    persist_findings_for_run(
        db,
        workspace_id=workspace_id,
        call_db_id=call.id,
        run_id=run.id,
        policy_version_id=pv.id,
        revision=run.revision,
        rule_results=rule_results,
        semantic_outcome=semantic_outcome,
    )

    if create_new_revision and run.revision > 1:
        supersede_prior_findings(
            db,
            workspace_id=workspace_id,
            call_db_id=call.id,
            new_run_id=run.id,
        )

    # Update call derived state
    call.lifecycle_status = timeline.lifecycle_status
    if has_violation:
        call.verification_status = "VIOLATIONS_DETECTED"
    elif has_inconclusive:
        call.verification_status = "INCONCLUSIVE"
    else:
        call.verification_status = "VERIFIED"

    call.authentication_status = call_state.authentication_status
    call.consent_status = call_state.consent_status
    call.escalation_status = call_state.escalation_status
    if ordered_events:
        call.last_sequence_no = max(ev.sequence_no for ev in ordered_events)
        call.expected_sequence_no = call.last_sequence_no + 1
    if call_state.lifecycle == "ended":
        ended_evs = [ev for ev in ordered_events if ev.event_type == "call_ended"]
        if ended_evs:
            call.ended_at = ended_evs[-1].event_time
    call.state_version += 1
    call.updated_at = utcnow()
    call.state_snapshot_json = {
        "authentication_status": call.authentication_status,
        "consent_status": call.consent_status,
        "escalation_status": call.escalation_status,
        "lifecycle": call_state.lifecycle,
        "missing_sequences": timeline.missing_sequences,
        "collision_sequences": sorted(timeline.collision_sequences),
        "latest_revision": run.revision,
        "ai_status": semantic_outcome.ai_status,
    }

    # Mark events processed (preserve UNSUPPORTED status)
    for ev in db_events:
        if ev.event_type in ALLOWLISTED_EVENT_TYPES and ev.processing_status != "PROCESSED":
            ev.processing_status = "PROCESSED"
            events_processed_total.labels(
                workspace_id=workspace_id,
                outcome=call.verification_status.lower(),
            ).inc()

    if create_new_revision and run.revision > 1:
        db.add(
            AuditLog(
                workspace_id=workspace_id,
                actor_id=actor_id,
                action="call.replayed",
                target_type="call",
                target_id=call.external_call_id,
                request_id=request_id,
                metadata_json={
                    "revision": run.revision,
                    "trigger_reason": eff_trigger,
                    "policy_version_id": pv.id,
                    "engine_version": eff_engine,
                },
            )
        )

    db.flush()
    return run


def replay_call_by_external_id(
    db: Session,
    *,
    workspace_id: str,
    external_call_id: str,
    policy_version_id: str | None = None,
    engine_version: str | None = None,
    actor_id: str = "operator",
    request_id: str = "replay_req",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Explicitly replay an existing immutable call trace under a chosen policy/engine version."""
    call = db.execute(
        select(Call).where(Call.workspace_id == workspace_id, Call.external_call_id == external_call_id)
    ).scalar_one_or_none()
    if call is None:
        raise LookupError("Call not found")

    prior_runs = db.execute(
        select(VerificationRun)
        .where(VerificationRun.call_id == call.id, VerificationRun.workspace_id == workspace_id)
        .order_by(VerificationRun.revision.desc())
    ).scalars().all()
    prev_run = prior_runs[0] if prior_runs else None

    new_run = verify_call_in_transaction(
        db,
        workspace_id=workspace_id,
        call_db_id=call.id,
        trigger_reason="manual_replay",
        policy_version_id=policy_version_id,
        engine_version=engine_version,
        force_new_revision=True,
        within_grace_window=False,
        settings=settings,
        actor_id=actor_id,
        request_id=request_id,
    )

    prev_violations = (
        {r["rule_id"] for r in prev_run.rule_outcomes_json if r["outcome"] == "VIOLATION"}
        if prev_run
        else set()
    )
    new_violations = {r["rule_id"] for r in new_run.rule_outcomes_json if r["outcome"] == "VIOLATION"}

    return {
        "call_id": call.external_call_id,
        "run_id": new_run.id,
        "revision": new_run.revision,
        "previous_revision": prev_run.revision if prev_run else None,
        "policy_version_id": new_run.policy_version_id,
        "engine_version": new_run.engine_version,
        "status": new_run.status,
        "ai_status": new_run.ai_status,
        "diff": {
            "added_violations": sorted(new_violations - prev_violations),
            "resolved_violations": sorted(prev_violations - new_violations),
            "unchanged_violations": sorted(new_violations & prev_violations),
        },
    }
