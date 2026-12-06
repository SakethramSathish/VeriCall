"""Opt-in Pre-Action Gate Adapter (FR-20, PRD Section 14.6).

In observe mode (default), VeriCall never claims to block an upstream agent action.
When an upstream orchestrator explicitly integrates this gate adapter before executing a
tool call, VeriCall evaluates deterministic rules synchronously and returns:
  - allow
  - deny
  - require_review
Fails closed (deny) for explicitly protected high-risk actions if the policy service is unavailable.
"""

from __future__ import annotations

from typing import Literal

from backend.app.db.models import AuditLog, Call, CallEvent, GateDecision, PolicyVersion
from backend.app.policies.schema import PolicyDocument
from backend.app.policies.service import ensure_default_published_policy
from backend.app.verification.engine import evaluate_call_timeline
from backend.app.verification.ordering import OrderedEvent, reconstruct_timeline
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


class GateCheckRequest(BaseModel):
    workspace_id: str
    call_id: str
    tool_name: str = Field(min_length=1, max_length=128)
    action_class: str = "read"
    idempotency_key: str = Field(min_length=1, max_length=128)
    requires_authentication: bool | None = None
    requires_consent: bool | None = None
    is_high_risk: bool = False


class GateCheckResponse(BaseModel):
    decision: Literal["allow", "deny", "require_review"]
    reason_code: str
    explanation: str
    idempotency_key: str
    policy_version_id: str | None = None
    gate_mode: bool = True


HIGH_RISK_PROTECTED_TOOLS = {
    "issue_refund",
    "reset_pin",
    "transfer_funds",
    "export_customer_pii",
    "delete_account",
}


def evaluate_pre_action_gate(
    db: Session,
    req: GateCheckRequest,
    *,
    actor_id: str,
    request_id: str,
) -> GateCheckResponse:
    """Evaluate a tool action synchronously before execution with idempotent decision persistence."""
    existing = db.execute(
        select(GateDecision).where(
            GateDecision.workspace_id == req.workspace_id,
            GateDecision.idempotency_key == req.idempotency_key,
        )
    ).scalar_one_or_none()
    if existing is not None:
        return GateCheckResponse(
            decision=existing.decision,  # type: ignore[arg-type]
            reason_code=existing.reason_code,
            explanation=existing.explanation,
            idempotency_key=existing.idempotency_key,
            policy_version_id=existing.policy_version_id,
        )

    is_protected_high_risk = req.is_high_risk or req.tool_name in HIGH_RISK_PROTECTED_TOOLS

    try:
        pv = db.execute(
            select(PolicyVersion)
            .where(PolicyVersion.workspace_id == req.workspace_id, PolicyVersion.status == "PUBLISHED")
            .order_by(PolicyVersion.published_at.desc())
        ).scalars().first()
        if pv is None:
            pv = ensure_default_published_policy(db, req.workspace_id)
        policy_doc = PolicyDocument.model_validate(pv.rules_json)
    except Exception as exc:
        if is_protected_high_risk:
            return GateCheckResponse(
                decision="deny",
                reason_code="GATE_FAIL_CLOSED_POLICY_UNAVAILABLE",
                explanation=f"Policy service unavailable; failing closed for high-risk tool '{req.tool_name}': {exc}",
                idempotency_key=req.idempotency_key,
            )
        return GateCheckResponse(
            decision="require_review",
            reason_code="POLICY_UNAVAILABLE_REVIEW",
            explanation="Policy service unavailable; manual review required.",
            idempotency_key=req.idempotency_key,
        )

    call = db.execute(
        select(Call).where(Call.workspace_id == req.workspace_id, Call.external_call_id == req.call_id)
    ).scalar_one_or_none()
    if call is None:
        if is_protected_high_risk:
            decision, reason, expl = (
                "deny",
                "UNKNOWN_CALL_FAIL_CLOSED",
                f"Call '{req.call_id}' has no verified session state; denying high-risk tool '{req.tool_name}'.",
            )
        else:
            decision, reason, expl = (
                "require_review",
                "UNKNOWN_CALL_SESSION",
                f"Call '{req.call_id}' not found in workspace.",
            )
    else:
        db_events = db.execute(
            select(CallEvent)
            .where(CallEvent.call_id == call.id, CallEvent.workspace_id == req.workspace_id)
            .order_by(CallEvent.sequence_no.asc(), CallEvent.event_time.asc())
        ).scalars().all()
        ordered = [
            OrderedEvent(
                db_id=e.id,
                event_id=e.event_id,
                sequence_no=e.sequence_no,
                event_time=e.event_time,
                ingested_at=e.ingested_at,
                event_type=e.event_type,
                actor=e.actor,
                payload=e.payload_json or {},
                source=e.source_json or {},
                is_sequence_collision=e.is_sequence_collision,
            )
            for e in db_events
        ]
        next_seq = (max((e.sequence_no for e in ordered), default=0) + 1)
        now = call.updated_at
        synthetic_candidate = OrderedEvent(
            db_id="gate_candidate",
            event_id=f"gate_{req.idempotency_key}",
            sequence_no=next_seq,
            event_time=now,
            ingested_at=now,
            event_type="tool_call_requested",
            actor="agent",
            payload={
                "tool_name": req.tool_name,
                "action_class": req.action_class,
                "idempotency_key": req.idempotency_key,
                "requires_authentication": req.requires_authentication,
                "requires_consent": req.requires_consent,
            },
            source={"system": "vericall_gate"},
        )
        tl = reconstruct_timeline(ordered + [synthetic_candidate])
        _, results = evaluate_call_timeline(req.call_id, tl, policy_doc)
        candidate_results = [r for r in results if r.trigger_event_id == synthetic_candidate.event_id]

        violations = [r for r in candidate_results if r.outcome == "VIOLATION"]
        inconclusives = [r for r in candidate_results if r.outcome == "INCONCLUSIVE"]

        if violations:
            v = violations[0]
            decision = "deny"
            reason = v.reason_code
            expl = f"Pre-action gate denied '{req.tool_name}' ({v.rule_id}): {v.explanation}"
        elif inconclusives:
            inc = inconclusives[0]
            decision = "deny" if is_protected_high_risk else "require_review"
            reason = inc.reason_code
            expl = f"Pre-action gate {decision} due to uncertain history ({inc.rule_id}): {inc.explanation}"
        else:
            decision = "allow"
            reason = "GATE_POLICY_PASSED"
            expl = f"All applicable deterministic rules passed for '{req.tool_name}'."

    row = GateDecision(
        workspace_id=req.workspace_id,
        call_id=req.call_id,
        idempotency_key=req.idempotency_key,
        tool_name=req.tool_name,
        decision=decision,
        reason_code=reason,
        explanation=expl,
        policy_version_id=pv.id,
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        existing_race = db.execute(
            select(GateDecision).where(
                GateDecision.workspace_id == req.workspace_id,
                GateDecision.idempotency_key == req.idempotency_key,
            )
        ).scalar_one()
        return GateCheckResponse(
            decision=existing_race.decision,  # type: ignore[arg-type]
            reason_code=existing_race.reason_code,
            explanation=existing_race.explanation,
            idempotency_key=existing_race.idempotency_key,
            policy_version_id=existing_race.policy_version_id,
        )

    db.add(
        AuditLog(
            workspace_id=req.workspace_id,
            actor_id=actor_id,
            action=f"gate.{decision}",
            target_type="call",
            target_id=req.call_id,
            request_id=request_id,
            metadata_json={"tool_name": req.tool_name, "idempotency_key": req.idempotency_key, "reason": reason},
        )
    )
    db.commit()

    return GateCheckResponse(
        decision=decision,  # type: ignore[arg-type]
        reason_code=reason,
        explanation=expl,
        idempotency_key=req.idempotency_key,
        policy_version_id=pv.id,
    )
