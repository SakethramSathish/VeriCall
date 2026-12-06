"""Evidence-linked findings management, deduplication, and append-only review lifecycle."""

from __future__ import annotations

from typing import Any

from backend.app.db.models import AuditLog, Finding, ReviewAction, utcnow
from backend.app.observability.metrics import findings_total
from backend.app.semantic.evaluator import SemanticEvaluationOutcome
from backend.app.verification.engine import RuleResult, build_finding_dedupe_key
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

VALID_FINDING_TRANSITIONS: dict[str, set[str]] = {
    "OPEN": {"ACKNOWLEDGED", "UNDER_REVIEW", "CONFIRMED", "FALSE_POSITIVE", "RESOLVED", "SUPERSEDED"},
    "ACKNOWLEDGED": {"UNDER_REVIEW", "CONFIRMED", "FALSE_POSITIVE", "RESOLVED", "SUPERSEDED"},
    "UNDER_REVIEW": {"CONFIRMED", "FALSE_POSITIVE", "RESOLVED", "SUPERSEDED"},
    "CONFIRMED": {"RESOLVED", "SUPERSEDED"},
    "FALSE_POSITIVE": {"UNDER_REVIEW", "SUPERSEDED"},
    "RESOLVED": {"UNDER_REVIEW", "SUPERSEDED"},
    "SUPERSEDED": set(),
}


class InvalidFindingTransitionError(Exception):
    pass


class FindingNotFoundError(Exception):
    pass


def persist_findings_for_run(
    db: Session,
    *,
    workspace_id: str,
    call_db_id: str,
    run_id: str,
    policy_version_id: str,
    revision: int,
    rule_results: list[RuleResult],
    semantic_outcome: SemanticEvaluationOutcome,
) -> list[Finding]:
    """Persist deterministic VIOLATION/INCONCLUSIVE findings and AI semantic findings idempotently."""
    created_or_existing: list[Finding] = []

    for res in rule_results:
        if res.outcome not in {"VIOLATION", "INCONCLUSIVE"}:
            continue

        dedupe_key = build_finding_dedupe_key(
            workspace_id=workspace_id,
            call_id=call_db_id,
            policy_version_id=policy_version_id,
            rule_id=res.rule_id,
            trigger_event_id=res.trigger_event_id,
            revision=revision,
        )
        # Distinguish inconclusive evidence gaps cleanly in rule_id/reason_code while keeping rule_id traceable
        existing = db.execute(
            select(Finding).where(
                Finding.workspace_id == workspace_id,
                Finding.dedupe_key == dedupe_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            created_or_existing.append(existing)
            continue

        severity = (res.severity or "medium").lower()
        summary_prefix = "[INCONCLUSIVE] " if res.outcome == "INCONCLUSIVE" else ""
        finding = Finding(
            workspace_id=workspace_id,
            call_id=call_db_id,
            run_id=run_id,
            policy_version_id=policy_version_id,
            rule_id=res.rule_id,
            source_type="deterministic",
            severity=severity,
            status="OPEN",
            dedupe_key=dedupe_key,
            trigger_event_id=res.trigger_event_id,
            evidence_event_ids_json=res.evidence_event_ids,
            confidence=None if res.outcome == "INCONCLUSIVE" else 1.0,
            summary=f"{summary_prefix}{res.rule_id}: {res.explanation}",
            explanation=res.explanation,
            reason_code=res.reason_code,
            remediation=res.remediation,
            ai_metadata_json=None,
        )
        try:
            with db.begin_nested():
                db.add(finding)
                db.flush()
            findings_total.labels(
                workspace_id=workspace_id,
                rule_id=res.rule_id,
                severity=severity,
                source_type="deterministic",
            ).inc()
            created_or_existing.append(finding)
        except IntegrityError:
            existing_race = db.execute(
                select(Finding).where(
                    Finding.workspace_id == workspace_id,
                    Finding.dedupe_key == dedupe_key,
                )
            ).scalar_one()
            created_or_existing.append(existing_race)

    # Persist separate AI semantic findings if flagged or needs_human_review
    for idx, assessment in enumerate(semantic_outcome.assessments):
        if assessment.status == "clear":
            continue
        trig_id = assessment.evidence[0].message_id if assessment.evidence else f"sem_{idx}"
        dedupe_key = build_finding_dedupe_key(
            workspace_id=workspace_id,
            call_id=call_db_id,
            policy_version_id=policy_version_id,
            rule_id=assessment.policy_code,
            trigger_event_id=trig_id,
            revision=revision,
        )
        existing_sem = db.execute(
            select(Finding).where(
                Finding.workspace_id == workspace_id,
                Finding.dedupe_key == dedupe_key,
            )
        ).scalar_one_or_none()
        if existing_sem is not None:
            created_or_existing.append(existing_sem)
            continue

        evidence_ids = [ev.message_id for ev in assessment.evidence]
        finding = Finding(
            workspace_id=workspace_id,
            call_id=call_db_id,
            run_id=run_id,
            policy_version_id=policy_version_id,
            rule_id=assessment.policy_code,
            source_type="semantic",
            severity=assessment.severity_suggestion,
            status="UNDER_REVIEW" if assessment.needs_human_review else "OPEN",
            dedupe_key=dedupe_key,
            trigger_event_id=trig_id,
            evidence_event_ids_json=evidence_ids,
            confidence=assessment.confidence,
            summary=f"[AI Semantic] {assessment.policy_code}: {assessment.explanation}",
            explanation=assessment.explanation,
            reason_code=assessment.risk_category.upper(),
            remediation="Human reviewer triage required for AI-flagged contextual risk.",
            ai_metadata_json={
                **semantic_outcome.metadata,
                "assessment_id": assessment.assessment_id,
                "evidence_spans": [e.model_dump() for e in assessment.evidence],
                "needs_human_review": assessment.needs_human_review,
            },
        )
        try:
            with db.begin_nested():
                db.add(finding)
                db.flush()
            findings_total.labels(
                workspace_id=workspace_id,
                rule_id=assessment.policy_code,
                severity=assessment.severity_suggestion,
                source_type="semantic",
            ).inc()
            created_or_existing.append(finding)
        except IntegrityError:
            existing_race = db.execute(
                select(Finding).where(
                    Finding.workspace_id == workspace_id,
                    Finding.dedupe_key == dedupe_key,
                )
            ).scalar_one()
            created_or_existing.append(existing_race)

    return created_or_existing


def supersede_prior_findings(
    db: Session,
    *,
    workspace_id: str,
    call_db_id: str,
    new_run_id: str,
) -> int:
    """Mark findings from earlier runs of a call as SUPERSEDED without deleting history."""
    prior_findings = db.execute(
        select(Finding).where(
            Finding.workspace_id == workspace_id,
            Finding.call_id == call_db_id,
            Finding.run_id != new_run_id,
            Finding.status != "SUPERSEDED",
        )
    ).scalars().all()

    count = 0
    for f in prior_findings:
        prior_status = f.status
        f.status = "SUPERSEDED"
        f.updated_at = utcnow()
        db.add(
            ReviewAction(
                workspace_id=workspace_id,
                finding_id=f.id,
                actor_user_id="system_replay",
                prior_status=prior_status,
                new_status="SUPERSEDED",
                note=f"Superseded by replay verification run {new_run_id}.",
            )
        )
        count += 1
    return count


def review_finding(
    db: Session,
    *,
    workspace_id: str,
    finding_id: str,
    new_status: str,
    note: str,
    actor_id: str,
    request_id: str,
) -> tuple[Finding, ReviewAction]:
    """Transition finding disposition and record append-only review & audit entries."""
    finding = db.execute(
        select(Finding).where(
            Finding.id == finding_id,
            Finding.workspace_id == workspace_id,
        )
    ).scalar_one_or_none()
    if finding is None:
        raise FindingNotFoundError("Finding not found")

    target_status = new_status.upper()
    allowed = VALID_FINDING_TRANSITIONS.get(finding.status, set())
    if target_status not in allowed:
        raise InvalidFindingTransitionError(
            f"Cannot transition finding from {finding.status} to {target_status}"
        )

    prior = finding.status
    finding.status = target_status
    finding.updated_at = utcnow()

    action = ReviewAction(
        workspace_id=workspace_id,
        finding_id=finding.id,
        actor_user_id=actor_id,
        prior_status=prior,
        new_status=target_status,
        note=note,
    )
    db.add(action)
    db.add(
        AuditLog(
            workspace_id=workspace_id,
            actor_id=actor_id,
            action="finding.reviewed",
            target_type="finding",
            target_id=finding.id,
            request_id=request_id,
            metadata_json={
                "prior_status": prior,
                "new_status": target_status,
                "note_length": len(note),
            },
        )
    )
    db.flush()
    return finding, action


def serialize_finding(finding: Finding, call_external_id: str | None = None) -> dict[str, Any]:
    return {
        "finding_id": finding.id,
        "workspace_id": finding.workspace_id,
        "call_id": call_external_id or finding.call_id,
        "call_db_id": finding.call_id,
        "verification_run_id": finding.run_id,
        "policy_version_id": finding.policy_version_id,
        "rule_id": finding.rule_id,
        "source_type": finding.source_type,
        "severity": finding.severity,
        "status": finding.status,
        "confidence": finding.confidence,
        "summary": finding.summary,
        "explanation": finding.explanation,
        "reason_code": finding.reason_code,
        "remediation": finding.remediation,
        "trigger_event_id": finding.trigger_event_id,
        "evidence_event_ids": finding.evidence_event_ids_json,
        "ai_metadata": finding.ai_metadata_json,
        "dedupe_key": finding.dedupe_key,
        "created_at": finding.created_at.isoformat(),
        "updated_at": finding.updated_at.isoformat(),
    }
