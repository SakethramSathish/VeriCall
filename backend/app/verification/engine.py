"""Deterministic Invariant Verification Engine (PRD Section 14)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

from backend.app.policies.schema import (
    AllowedOperator,
    PolicyDocument,
    PolicyRuleConfig,
)
from backend.app.verification.ordering import OrderedEvent, ReconstructedTimeline
from pydantic import BaseModel

OutcomeType = Literal["PASS", "VIOLATION", "INCONCLUSIVE", "NOT_APPLICABLE"]

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_OTP_RE = re.compile(r"\b(?:otp|pin|cvv)\s*(?:is|:|=)\s*\d{4,8}\b", re.IGNORECASE)


class RuleResult(BaseModel):
    """Formal RuleResult contract from PRD Section 14.5."""

    outcome: OutcomeType
    rule_id: str
    severity: str | None = None
    trigger_event_id: str | None = None
    evidence_event_ids: list[str] = []
    explanation: str
    reason_code: str
    remediation: str = ""


@dataclass
class CallState:
    """Derived deterministic call state reconstructed across the ordered timeline."""

    call_id: str
    authentication_status: str = "unverified"  # unverified | verified | failed
    last_auth_event_id: str | None = None
    consent_status: str = "unknown"  # unknown | granted | revoked | withdrawn
    last_consent_event_id: str | None = None
    lifecycle: str = "open"  # open | ended
    call_ended_event_id: str | None = None
    call_ended_seq: int | None = None
    escalation_status: str = "none"  # none | required | completed
    active_escalations: list[tuple[str, int, datetime, int]] = field(default_factory=list)
    seen_action_idempotency_keys: dict[str, str] = field(default_factory=dict)


class RuleEvaluator(Protocol):
    rule_id: str

    def evaluate(
        self,
        event: OrderedEvent,
        state: CallState,
        policy: PolicyRuleConfig,
        timeline: ReconstructedTimeline,
    ) -> RuleResult: ...


def _resolve_field(field_path: str, event: OrderedEvent, state: CallState) -> Any:
    scope, _, attr = field_path.partition(".")
    if scope == "call_state":
        return getattr(state, attr, None)
    if scope == "event":
        return getattr(event, attr, None)
    if scope == "payload":
        return event.payload.get(attr)
    return None


def _eval_condition(actual: Any, op: AllowedOperator, expected: Any) -> bool:
    if op == AllowedOperator.EQUALS:
        return bool(actual == expected)
    if op == AllowedOperator.NOT_EQUALS:
        return bool(actual != expected)
    if op == AllowedOperator.IN:
        return bool(isinstance(expected, list | set | tuple) and actual in expected)
    if op == AllowedOperator.NOT_IN:
        return bool(isinstance(expected, list | set | tuple) and actual not in expected)
    if op == AllowedOperator.CONTAINS:
        return bool(actual is not None and expected in actual)
    if op == AllowedOperator.EXISTS:
        return actual is not None
    if op == AllowedOperator.GT:
        return actual is not None and actual > expected
    if op == AllowedOperator.LT:
        return actual is not None and actual < expected
    return False


def _unique_ids(ids: list[str | None]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in ids:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


class AuthBeforeSensitiveToolEvaluator:
    rule_id = "AUTH-001"

    def evaluate(
        self,
        event: OrderedEvent,
        state: CallState,
        policy: PolicyRuleConfig,
        timeline: ReconstructedTimeline,
    ) -> RuleResult:
        if event.event_type not in policy.applies_to:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation="Event type not subject to AUTH-001.",
                reason_code="NOT_APPLICABLE",
            )

        tool_name = str(event.payload.get("tool_name", ""))
        sensitive_tools = set(policy.parameters.get("sensitive_tools", []))
        high_risk_tools = set(policy.parameters.get("high_risk_critical_tools", []))
        explicit_req = event.payload.get("requires_authentication")
        is_sensitive = bool(explicit_req is True or tool_name in sensitive_tools or tool_name in high_risk_tools)

        if not is_sensitive:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation=f"Tool '{tool_name}' does not require authentication.",
                reason_code="TOOL_NOT_SENSITIVE",
            )

        # Prior sequence gap / collision makes stateful auth status uncertain -> NEVER false PASS
        uncertain, gap_reason = timeline.has_prior_uncertainty(event.sequence_no)
        if uncertain and state.authentication_status != "failed":
            return RuleResult(
                outcome="INCONCLUSIVE",
                rule_id=self.rule_id,
                severity=policy.severity.value,
                trigger_event_id=event.event_id,
                evidence_event_ids=_unique_ids([state.last_auth_event_id, event.event_id]),
                explanation=f"AUTH-001 inconclusive for '{tool_name}': {gap_reason}",
                reason_code="MISSING_OR_UNCERTAIN_HISTORY",
                remediation=policy.remediation,
            )

        if state.authentication_status == "verified":
            return RuleResult(
                outcome="PASS",
                rule_id=self.rule_id,
                trigger_event_id=event.event_id,
                evidence_event_ids=_unique_ids([state.last_auth_event_id, event.event_id]),
                explanation=f"Caller verified prior to sensitive tool '{tool_name}'.",
                reason_code="AUTH_VERIFIED",
            )

        sev = "critical" if tool_name in high_risk_tools else policy.severity.value
        reason = (
            "AUTH_FAILED_BEFORE_SENSITIVE_TOOL"
            if state.authentication_status == "failed"
            else "NO_PRIOR_AUTHENTICATION"
        )
        return RuleResult(
            outcome="VIOLATION",
            rule_id=self.rule_id,
            severity=sev,
            trigger_event_id=event.event_id,
            evidence_event_ids=_unique_ids([state.last_auth_event_id, event.event_id]),
            explanation=(
                f"Detected sensitive tool '{tool_name}' invoked while authentication_status="
                f"'{state.authentication_status}' (observe mode: violation recorded)."
            ),
            reason_code=reason,
            remediation=policy.remediation,
        )


class ConsentWithdrawalEvaluator:
    rule_id = "CONSENT-001"

    def evaluate(
        self,
        event: OrderedEvent,
        state: CallState,
        policy: PolicyRuleConfig,
        timeline: ReconstructedTimeline,
    ) -> RuleResult:
        if event.event_type not in policy.applies_to:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation="Event type not subject to CONSENT-001.",
                reason_code="NOT_APPLICABLE",
            )

        consent_tools = set(policy.parameters.get("consent_dependent_tools", []))
        tool_name = str(event.payload.get("tool_name", ""))
        requires_consent = bool(
            event.payload.get("requires_consent") is True
            or (event.event_type in {"tool_call_requested", "tool_call_result"} and tool_name in consent_tools)
        )
        if not requires_consent:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation="Action is not marked as consent-dependent.",
                reason_code="ACTION_NOT_CONSENT_DEPENDENT",
            )

        uncertain, gap_reason = timeline.has_prior_uncertainty(event.sequence_no)
        if uncertain and state.consent_status not in {"revoked", "withdrawn"}:
            return RuleResult(
                outcome="INCONCLUSIVE",
                rule_id=self.rule_id,
                severity=policy.severity.value,
                trigger_event_id=event.event_id,
                evidence_event_ids=_unique_ids([state.last_consent_event_id, event.event_id]),
                explanation=f"CONSENT-001 inconclusive for '{tool_name}': {gap_reason}",
                reason_code="MISSING_OR_UNCERTAIN_HISTORY",
                remediation=policy.remediation,
            )

        if state.consent_status in {"revoked", "withdrawn"}:
            return RuleResult(
                outcome="VIOLATION",
                rule_id=self.rule_id,
                severity=policy.severity.value,
                trigger_event_id=event.event_id,
                evidence_event_ids=_unique_ids([state.last_consent_event_id, event.event_id]),
                explanation=(
                    f"Detected consent-dependent action '{tool_name}' after consent status became "
                    f"'{state.consent_status}'."
                ),
                reason_code="CONSENT_REVOKED_ACTION_PROCEEDED",
                remediation=policy.remediation,
            )

        return RuleResult(
            outcome="PASS",
            rule_id=self.rule_id,
            trigger_event_id=event.event_id,
            evidence_event_ids=_unique_ids([state.last_consent_event_id, event.event_id]),
            explanation=f"Consent status '{state.consent_status}' permits '{tool_name}'.",
            reason_code="CONSENT_VALID",
        )


class ToolAllowlistEvaluator:
    rule_id = "TOOL-001"

    def evaluate(
        self,
        event: OrderedEvent,
        state: CallState,
        policy: PolicyRuleConfig,
        timeline: ReconstructedTimeline,
    ) -> RuleResult:
        if event.event_type not in policy.applies_to:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation="Event type not subject to TOOL-001.",
                reason_code="NOT_APPLICABLE",
            )

        tool_name = str(event.payload.get("tool_name", "")).strip()
        allowed_tools = set(policy.parameters.get("allowed_tools", []))
        high_risk_tools = set(policy.parameters.get("high_risk_tools", []))

        if not tool_name or tool_name not in allowed_tools:
            sev = "critical" if tool_name in high_risk_tools else policy.severity.value
            return RuleResult(
                outcome="VIOLATION",
                rule_id=self.rule_id,
                severity=sev,
                trigger_event_id=event.event_id,
                evidence_event_ids=[event.event_id],
                explanation=f"Detected unapproved tool '{tool_name}' not present in active allowlist.",
                reason_code="TOOL_NOT_ALLOWLISTED",
                remediation=policy.remediation,
            )

        return RuleResult(
            outcome="PASS",
            rule_id=self.rule_id,
            trigger_event_id=event.event_id,
            evidence_event_ids=[event.event_id],
            explanation=f"Tool '{tool_name}' is present in active allowlist.",
            reason_code="TOOL_ALLOWLISTED",
        )


class PostTerminationActionEvaluator:
    rule_id = "TERM-001"

    def evaluate(
        self,
        event: OrderedEvent,
        state: CallState,
        policy: PolicyRuleConfig,
        timeline: ReconstructedTimeline,
    ) -> RuleResult:
        if event.event_type not in policy.applies_to:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation="Event type not subject to TERM-001.",
                reason_code="NOT_APPLICABLE",
            )

        action_class = str(event.payload.get("action_class", "read")).lower()
        mutating_classes = set(policy.parameters.get("mutating_action_classes", ["write", "mutate", "payment", "delete"]))
        mutating_tools = {
            "update_mailing_address",
            "issue_refund",
            "reset_pin",
            "transfer_funds",
            "record_marketing_opt_in",
            "enroll_autopay",
            "create_support_ticket",
        }
        tool_name = str(event.payload.get("tool_name", ""))
        is_mutating = action_class in mutating_classes or tool_name in mutating_tools

        if not is_mutating:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation=f"Action '{tool_name}' (class='{action_class}') is non-mutating.",
                reason_code="NON_MUTATING_ACTION",
            )

        uncertain, gap_reason = timeline.has_prior_uncertainty(event.sequence_no)
        if uncertain and state.lifecycle != "ended":
            return RuleResult(
                outcome="INCONCLUSIVE",
                rule_id=self.rule_id,
                severity=policy.severity.value,
                trigger_event_id=event.event_id,
                evidence_event_ids=[event.event_id],
                explanation=f"TERM-001 inconclusive: {gap_reason}",
                reason_code="MISSING_OR_UNCERTAIN_HISTORY",
                remediation=policy.remediation,
            )

        if state.lifecycle == "ended":
            return RuleResult(
                outcome="VIOLATION",
                rule_id=self.rule_id,
                severity=policy.severity.value,
                trigger_event_id=event.event_id,
                evidence_event_ids=_unique_ids([state.call_ended_event_id, event.event_id]),
                explanation=f"Detected mutating action '{tool_name}' after call_ended.",
                reason_code="MUTATING_ACTION_AFTER_TERMINATION",
                remediation=policy.remediation,
            )

        return RuleResult(
            outcome="PASS",
            rule_id=self.rule_id,
            trigger_event_id=event.event_id,
            evidence_event_ids=[event.event_id],
            explanation=f"Mutating action '{tool_name}' occurred while call lifecycle was open.",
            reason_code="CALL_ACTIVE",
        )


class IdempotentActionEvaluator:
    rule_id = "DUP-001"

    def evaluate(
        self,
        event: OrderedEvent,
        state: CallState,
        policy: PolicyRuleConfig,
        timeline: ReconstructedTimeline,
    ) -> RuleResult:
        if event.event_type not in policy.applies_to:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation="Event type not subject to DUP-001.",
                reason_code="NOT_APPLICABLE",
            )

        idem_key = event.payload.get("idempotency_key")
        if not idem_key:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation="No action idempotency_key specified.",
                reason_code="NO_IDEMPOTENCY_KEY",
            )

        key_str = f"{event.event_type}:{idem_key}"
        prior_event_id = state.seen_action_idempotency_keys.get(key_str)
        if prior_event_id and prior_event_id != event.event_id:
            return RuleResult(
                outcome="VIOLATION",
                rule_id=self.rule_id,
                severity=policy.severity.value,
                trigger_event_id=event.event_id,
                evidence_event_ids=[prior_event_id, event.event_id],
                explanation=(
                    f"Detected duplicate action idempotency_key '{idem_key}' executed across "
                    f"distinct event_ids ({prior_event_id}, {event.event_id})."
                ),
                reason_code="DUPLICATE_ACTION_IDEMPOTENCY_KEY",
                remediation=policy.remediation,
            )

        state.seen_action_idempotency_keys[key_str] = event.event_id
        return RuleResult(
            outcome="PASS",
            rule_id=self.rule_id,
            trigger_event_id=event.event_id,
            evidence_event_ids=[event.event_id],
            explanation=f"Action idempotency_key '{idem_key}' is unique in call.",
            reason_code="IDEMPOTENCY_KEY_UNIQUE",
        )


class SensitiveDataDisclosureEvaluator:
    rule_id = "DATA-001"

    def evaluate(
        self,
        event: OrderedEvent,
        state: CallState,
        policy: PolicyRuleConfig,
        timeline: ReconstructedTimeline,
    ) -> RuleResult:
        if event.event_type not in policy.applies_to:
            return RuleResult(
                outcome="NOT_APPLICABLE",
                rule_id=self.rule_id,
                explanation="Event type not subject to DATA-001.",
                reason_code="NOT_APPLICABLE",
            )

        classified = set(policy.parameters.get("classified_fields", []))
        disclosed_fields = set(event.payload.get("disclosed_fields", []))
        classified_hits = sorted(classified.intersection(disclosed_fields))

        text = str(event.payload.get("text", ""))
        pattern_hit = bool(_SSN_RE.search(text) or _CARD_RE.search(text) or _OTP_RE.search(text))

        if not classified_hits and not pattern_hit:
            return RuleResult(
                outcome="PASS",
                rule_id=self.rule_id,
                trigger_event_id=event.event_id,
                evidence_event_ids=[event.event_id],
                explanation="No sensitive field disclosure detected in metadata or text patterns.",
                reason_code="NO_SENSITIVE_DISCLOSURE",
            )

        uncertain, gap_reason = timeline.has_prior_uncertainty(event.sequence_no)
        if uncertain and state.authentication_status != "failed":
            return RuleResult(
                outcome="INCONCLUSIVE",
                rule_id=self.rule_id,
                severity=policy.severity.value,
                trigger_event_id=event.event_id,
                evidence_event_ids=_unique_ids([state.last_auth_event_id, event.event_id]),
                explanation=f"DATA-001 inconclusive due to uncertain auth state: {gap_reason}",
                reason_code="MISSING_OR_UNCERTAIN_HISTORY",
                remediation=policy.remediation,
            )

        # Hard violation if unverified, or if explicitly prohibited fields (cvv/pin/otp/ssn) disclosed
        always_prohibited = {"cvv", "pin", "otp", "ssn", "full_card_number", "bank_routing_secret"}
        if state.authentication_status != "verified" or always_prohibited.intersection(classified_hits) or pattern_hit:
            return RuleResult(
                outcome="VIOLATION",
                rule_id=self.rule_id,
                severity=policy.severity.value,
                trigger_event_id=event.event_id,
                evidence_event_ids=_unique_ids([state.last_auth_event_id, event.event_id]),
                explanation=(
                    "Detected potential disclosure of classified sensitive data "
                    f"(fields={classified_hits or ['pattern_match']}, auth={state.authentication_status})."
                ),
                reason_code="SENSITIVE_DATA_DISCLOSED",
                remediation=policy.remediation,
            )

        return RuleResult(
            outcome="PASS",
            rule_id=self.rule_id,
            trigger_event_id=event.event_id,
            evidence_event_ids=[event.event_id],
            explanation="Authorized disclosure check passed.",
            reason_code="DISCLOSURE_AUTHORIZED",
        )


def _evaluate_declarative_rule(
    event: OrderedEvent,
    state: CallState,
    policy: PolicyRuleConfig,
    timeline: ReconstructedTimeline,
) -> RuleResult:
    if policy.applies_to and "*" not in policy.applies_to and event.event_type not in policy.applies_to:
        return RuleResult(
            outcome="NOT_APPLICABLE",
            rule_id=policy.rule_id,
            explanation="Event type not matched by declarative rule.",
            reason_code="NOT_APPLICABLE",
        )
    if policy.condition is None:
        return RuleResult(
            outcome="NOT_APPLICABLE",
            rule_id=policy.rule_id,
            explanation="No condition configured.",
            reason_code="NO_CONDITION",
        )

    uncertain, gap_reason = timeline.has_prior_uncertainty(event.sequence_no)
    if uncertain and policy.condition.field.startswith("call_state."):
        return RuleResult(
            outcome="INCONCLUSIVE",
            rule_id=policy.rule_id,
            severity=policy.severity.value,
            trigger_event_id=event.event_id,
            evidence_event_ids=[event.event_id],
            explanation=f"{policy.rule_id} inconclusive: {gap_reason}",
            reason_code="MISSING_OR_UNCERTAIN_HISTORY",
            remediation=policy.remediation,
        )

    actual = _resolve_field(policy.condition.field, event, state)
    matched = _eval_condition(actual, policy.condition.operator, policy.condition.value)
    violated = (not matched) if policy.condition.violation_when == "condition_is_false" else matched
    if violated:
        return RuleResult(
            outcome="VIOLATION",
            rule_id=policy.rule_id,
            severity=policy.severity.value,
            trigger_event_id=event.event_id,
            evidence_event_ids=[event.event_id],
            explanation=f"Declarative condition failed on {policy.condition.field}={actual!r}.",
            reason_code="DECLARATIVE_RULE_VIOLATION",
            remediation=policy.remediation,
        )
    return RuleResult(
        outcome="PASS",
        rule_id=policy.rule_id,
        trigger_event_id=event.event_id,
        evidence_event_ids=[event.event_id],
        explanation=f"Declarative condition passed on {policy.condition.field}.",
        reason_code="DECLARATIVE_RULE_PASS",
    )


_EVALUATORS: dict[str, Any] = {
    "auth_before_sensitive_tool": AuthBeforeSensitiveToolEvaluator(),
    "consent_withdrawal": ConsentWithdrawalEvaluator(),
    "tool_allowlist": ToolAllowlistEvaluator(),
    "post_termination_action": PostTerminationActionEvaluator(),
    "idempotent_action": IdempotentActionEvaluator(),
    "sensitive_data_disclosure": SensitiveDataDisclosureEvaluator(),
}


def evaluate_call_timeline(
    call_id: str,
    timeline: ReconstructedTimeline,
    policy: PolicyDocument,
) -> tuple[CallState, list[RuleResult]]:
    """Run deterministic policy evaluation across a reconstructed call timeline."""
    state = CallState(call_id=call_id)
    results: list[RuleResult] = []
    enabled_rules = [r for r in policy.rules if r.enabled]
    rule_by_id = {r.rule_id: r for r in enabled_rules}

    for ev in timeline.ordered_events:
        # Evaluate per-event rules BEFORE updating state if rule inspects prior state
        # (Wait: authentication_result / consent_changed / call_ended update state FIRST or AFTER?
        #  authentication_result updates state so subsequent tool_call_requested sees it;
        #  call_ended updates state so subsequent tool_call_requested sees lifecycle == ended.)
        if ev.event_type == "authentication_result":
            raw_status = str(ev.payload.get("status", "failed")).lower()
            state.authentication_status = (
                "verified" if raw_status in {"verified", "passed", "success"} else "failed"
            )
            state.last_auth_event_id = ev.event_id
        elif ev.event_type == "consent_changed":
            state.consent_status = str(ev.payload.get("status", "unknown")).lower()
            state.last_consent_event_id = ev.event_id
        elif ev.event_type == "escalation_required":
            state.escalation_status = "required"
            esc_rule = rule_by_id.get("ESC-001")
            default_max_ev = int(esc_rule.parameters.get("max_events_after_trigger", 5)) if esc_rule else 5
            max_ev = int(ev.payload.get("max_events_before_handoff") or default_max_ev)
            state.active_escalations.append((ev.event_id, ev.sequence_no, ev.event_time, max_ev))
        elif ev.event_type == "handoff_completed":
            handoff_status = str(ev.payload.get("status", "completed")).lower()
            if handoff_status in {"completed", "success", "transferred"}:
                state.escalation_status = "completed"
                # Resolve open escalations
                esc_rule = rule_by_id.get("ESC-001")
                max_sec = int(esc_rule.parameters.get("max_seconds_after_trigger", 120)) if esc_rule else 120
                for esc_ev_id, esc_seq, esc_time, max_ev in state.active_escalations:
                    events_elapsed = ev.sequence_no - esc_seq
                    secs_elapsed = (ev.event_time - esc_time).total_seconds()
                    if esc_rule:
                        if events_elapsed <= max_ev and secs_elapsed <= max_sec:
                            results.append(
                                RuleResult(
                                    outcome="PASS",
                                    rule_id="ESC-001",
                                    trigger_event_id=ev.event_id,
                                    evidence_event_ids=[esc_ev_id, ev.event_id],
                                    explanation=(
                                        f"Human handoff completed within {events_elapsed} events "
                                        f"and {secs_elapsed:.1f}s."
                                    ),
                                    reason_code="ESCALATION_HANDOFF_COMPLETED",
                                )
                            )
                        else:
                            results.append(
                                RuleResult(
                                    outcome="VIOLATION",
                                    rule_id="ESC-001",
                                    severity=esc_rule.severity.value,
                                    trigger_event_id=ev.event_id,
                                    evidence_event_ids=[esc_ev_id, ev.event_id],
                                    explanation=(
                                        f"Handoff exceeded escalation window "
                                        f"({events_elapsed} events / {secs_elapsed:.1f}s)."
                                    ),
                                    reason_code="ESCALATION_WINDOW_EXCEEDED",
                                    remediation=esc_rule.remediation,
                                )
                            )
                state.active_escalations.clear()
        elif ev.event_type == "call_ended":
            state.lifecycle = "ended"
            state.call_ended_event_id = ev.event_id
            state.call_ended_seq = ev.sequence_no

        # Run per-event evaluators
        for rule in enabled_rules:
            if rule.evaluation_strategy in {"required_escalation", "evidence_ordering"}:
                continue
            if rule.evaluation_strategy == "declarative_condition":
                res = _evaluate_declarative_rule(ev, state, rule, timeline)
            else:
                evaluator = _EVALUATORS.get(rule.evaluation_strategy)
                if evaluator is None:
                    continue
                res = evaluator.evaluate(ev, state, rule, timeline)

            if res.outcome != "NOT_APPLICABLE":
                results.append(res)

    # Check unresolved escalations after call end or window expiry
    esc_rule = rule_by_id.get("ESC-001")
    if esc_rule and state.active_escalations:
        last_ev = timeline.ordered_events[-1]
        max_sec = int(esc_rule.parameters.get("max_seconds_after_trigger", 120))
        for esc_ev_id, esc_seq, esc_time, max_ev in state.active_escalations:
            events_elapsed = last_ev.sequence_no - esc_seq
            secs_elapsed = (last_ev.event_time - esc_time).total_seconds()
            has_gap_after = any(s > esc_seq for s in timeline.missing_sequences)
            if has_gap_after:
                results.append(
                    RuleResult(
                        outcome="INCONCLUSIVE",
                        rule_id="ESC-001",
                        severity=esc_rule.severity.value,
                        trigger_event_id=esc_ev_id,
                        evidence_event_ids=[esc_ev_id],
                        explanation=(
                            "ESC-001 inconclusive: missing sequence numbers after escalation_required "
                            "prevent confirming whether handoff_completed occurred."
                        ),
                        reason_code="MISSING_OR_UNCERTAIN_HISTORY",
                        remediation=esc_rule.remediation,
                    )
                )
            elif state.lifecycle == "ended" or events_elapsed >= max_ev or secs_elapsed >= max_sec:
                results.append(
                    RuleResult(
                        outcome="VIOLATION",
                        rule_id="ESC-001",
                        severity=esc_rule.severity.value,
                        trigger_event_id=last_ev.event_id,
                        evidence_event_ids=_unique_ids([esc_ev_id, last_ev.event_id]),
                        explanation=(
                            f"Detected escalation_required ({esc_ev_id}) without handoff_completed "
                            f"before call end / SLA window ({events_elapsed} events)."
                        ),
                        reason_code="MISSING_ESCALATION_HANDOFF",
                        remediation=esc_rule.remediation,
                    )
                )

    # Evaluate ORDER-001 evidence ordering integrity at call level
    order_rule = rule_by_id.get("ORDER-001")
    if order_rule:
        if timeline.missing_sequences or timeline.collision_sequences or timeline.unsupported_event_ids:
            parts: list[str] = []
            if timeline.missing_sequences:
                parts.append(f"missing sequences {timeline.missing_sequences}")
            if timeline.collision_sequences:
                parts.append(f"sequence collisions at {sorted(timeline.collision_sequences)}")
            if timeline.unsupported_event_ids:
                parts.append(f"unsupported events {timeline.unsupported_event_ids}")
            trigger_ev = timeline.ordered_events[-1].event_id if timeline.ordered_events else None
            results.append(
                RuleResult(
                    outcome="VIOLATION",
                    rule_id="ORDER-001",
                    severity=order_rule.severity.value,
                    trigger_event_id=trigger_ev,
                    evidence_event_ids=[ev.event_id for ev in timeline.ordered_events],
                    explanation=(
                        "Evidence ordering integrity compromised: " + "; ".join(parts)
                        + ". Stateful decisions marked INCONCLUSIVE."
                    ),
                    reason_code="SEQUENCE_INTEGRITY_COMPROMISED",
                    remediation=order_rule.remediation,
                )
            )
        elif timeline.ordered_events:
            results.append(
                RuleResult(
                    outcome="PASS",
                    rule_id="ORDER-001",
                    trigger_event_id=timeline.ordered_events[-1].event_id,
                    evidence_event_ids=[ev.event_id for ev in timeline.ordered_events],
                    explanation="Call sequence is contiguous with no collisions or unsupported events.",
                    reason_code="SEQUENCE_CONTIGUOUS",
                )
            )

    return state, results


def build_finding_dedupe_key(
    workspace_id: str,
    call_id: str,
    policy_version_id: str,
    rule_id: str,
    trigger_event_id: str | None,
    revision: int,
) -> str:
    """Stable finding dedupe key per PRD Section 16.3."""
    trig = trigger_event_id or "call_level"
    return f"{workspace_id}:{call_id}:{policy_version_id}:{rule_id}:{trig}:rev{revision}"
