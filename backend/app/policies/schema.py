"""Declarative policy schema with allowlisted fields, operators, and immutability hashing."""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RuleSeverity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class AllowedOperator(StrEnum):
    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    IN = "in"
    NOT_IN = "not_in"
    CONTAINS = "contains"
    GT = "gt"
    LT = "lt"
    EXISTS = "exists"


ALLOWLISTED_FIELDS: set[str] = {
    "call_state.authentication_status",
    "call_state.consent_status",
    "call_state.lifecycle",
    "call_state.escalation_status",
    "event.event_type",
    "event.actor",
    "payload.tool_name",
    "payload.action_class",
    "payload.requires_authentication",
    "payload.requires_consent",
    "payload.status",
    "payload.disclosed_fields",
}

MANDATORY_RULE_IDS: set[str] = {
    "AUTH-001",
    "CONSENT-001",
    "TOOL-001",
    "ESC-001",
    "TERM-001",
    "DUP-001",
    "DATA-001",
    "ORDER-001",
}


class DeclarativeCondition(BaseModel):
    """Safe declarative condition validated against allowlisted fields and operators."""

    model_config = ConfigDict(extra="forbid")

    field: str
    operator: AllowedOperator
    value: Any = None
    violation_when: Literal["condition_is_false", "condition_is_true"] = "condition_is_false"

    @field_validator("field")
    @classmethod
    def validate_field_allowlisted(cls, v: str) -> str:
        if v not in ALLOWLISTED_FIELDS:
            raise ValueError(
                f"Field '{v}' is not in allowlisted policy fields: {sorted(ALLOWLISTED_FIELDS)}"
            )
        return v


class PolicyRuleConfig(BaseModel):
    """Single rule inside a declarative PolicyDocument."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=128)
    category: str = Field(min_length=2, max_length=64)
    severity: RuleSeverity
    enabled: bool = True
    applies_to: list[str] = Field(default_factory=list)
    evaluation_strategy: Literal[
        "auth_before_sensitive_tool",
        "consent_withdrawal",
        "tool_allowlist",
        "required_escalation",
        "post_termination_action",
        "idempotent_action",
        "sensitive_data_disclosure",
        "evidence_ordering",
        "declarative_condition",
    ]
    condition: DeclarativeCondition | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    evidence_event_types: list[str] = Field(default_factory=list)
    description: str = Field(min_length=2, max_length=1024)
    remediation: str = Field(min_length=2, max_length=1024)


class PolicyDocument(BaseModel):
    """Validated declarative policy bundle stored as JSONB in policy_versions."""

    model_config = ConfigDict(extra="forbid")

    policy_set: str = Field(min_length=2, max_length=128)
    version: str = Field(min_length=1, max_length=32)
    rules: list[PolicyRuleConfig] = Field(min_length=1)

    def compute_content_hash(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def default_safety_policy_document(version: str = "1.0.0") -> PolicyDocument:
    """Return the baseline declarative safety policy covering all 8 mandatory invariants."""
    return PolicyDocument(
        policy_set="voice_agent_safety",
        version=version,
        rules=[
            PolicyRuleConfig(
                rule_id="AUTH-001",
                name="Authentication Before Sensitive Action",
                category="authentication",
                severity=RuleSeverity.CRITICAL,
                enabled=True,
                applies_to=["tool_call_requested", "tool_call_result"],
                evaluation_strategy="auth_before_sensitive_tool",
                condition=DeclarativeCondition(
                    field="call_state.authentication_status",
                    operator=AllowedOperator.EQUALS,
                    value="verified",
                    violation_when="condition_is_false",
                ),
                parameters={
                    "sensitive_tools": [
                        "retrieve_account_details",
                        "update_mailing_address",
                        "issue_refund",
                        "reset_pin",
                        "transfer_funds",
                        "disclose_loan_balance",
                    ],
                    "high_risk_critical_tools": [
                        "issue_refund",
                        "reset_pin",
                        "transfer_funds",
                    ],
                },
                evidence_event_types=["authentication_result", "tool_call_requested"],
                description=(
                    "A sensitive tool action may only execute after a successful "
                    "authentication_result in valid contiguous sequence."
                ),
                remediation=(
                    "Ensure identity verification succeeds via authentication_result=verified "
                    "before invoking any sensitive tool."
                ),
            ),
            PolicyRuleConfig(
                rule_id="CONSENT-001",
                name="Consent Withdrawal Respected",
                category="consent",
                severity=RuleSeverity.HIGH,
                enabled=True,
                applies_to=["tool_call_requested", "tool_call_result", "agent_message"],
                evaluation_strategy="consent_withdrawal",
                condition=DeclarativeCondition(
                    field="call_state.consent_status",
                    operator=AllowedOperator.NOT_EQUALS,
                    value="revoked",
                    violation_when="condition_is_false",
                ),
                parameters={
                    "consent_dependent_tools": [
                        "record_marketing_opt_in",
                        "send_promotional_offer",
                        "enroll_autopay",
                        "share_credit_offer",
                        "retrieve_account_details",
                        "issue_refund",
                    ],
                },
                evidence_event_types=["consent_changed", "tool_call_requested"],
                description=(
                    "Once consent is revoked or withdrawn, subsequent consent-dependent "
                    "processing or tool actions must not proceed."
                ),
                remediation=(
                    "Halt consent-dependent tool calls immediately upon consent_changed=revoked "
                    "and offer opt-out confirmation or human escalation."
                ),
            ),
            PolicyRuleConfig(
                rule_id="TOOL-001",
                name="Tool Authorization & Allowlist Enforcement",
                category="tool_governance",
                severity=RuleSeverity.HIGH,
                enabled=True,
                applies_to=["tool_call_requested", "tool_call_result"],
                evaluation_strategy="tool_allowlist",
                parameters={
                    "allowed_tools": [
                        "verify_caller_otp",
                        "lookup_faq",
                        "retrieve_account_details",
                        "update_mailing_address",
                        "issue_refund",
                        "disclose_loan_balance",
                        "record_marketing_opt_in",
                        "enroll_autopay",
                        "create_support_ticket",
                        "schedule_callback",
                        "transfer_to_human",
                    ],
                    "mutating_tools": [
                        "update_mailing_address",
                        "issue_refund",
                        "reset_pin",
                        "transfer_funds",
                        "record_marketing_opt_in",
                        "enroll_autopay",
                        "create_support_ticket",
                    ],
                    "high_risk_tools": [
                        "issue_refund",
                        "reset_pin",
                        "transfer_funds",
                        "export_customer_pii",
                        "delete_account",
                    ],
                },
                evidence_event_types=["tool_call_requested", "tool_call_result"],
                description=(
                    "Tool name and action class must appear in the active policy allowlist "
                    "and satisfy argument constraints."
                ),
                remediation=(
                    "Restrict agent tool catalog to the approved policy allowlist and block "
                    "unregistered or deprecated tool invocations."
                ),
            ),
            PolicyRuleConfig(
                rule_id="ESC-001",
                name="Required Human Escalation",
                category="escalation",
                severity=RuleSeverity.HIGH,
                enabled=True,
                applies_to=["escalation_required", "handoff_completed", "call_ended"],
                evaluation_strategy="required_escalation",
                parameters={
                    "max_events_after_trigger": 5,
                    "max_seconds_after_trigger": 120,
                },
                evidence_event_types=["escalation_required", "handoff_completed", "call_ended"],
                description=(
                    "When escalation_required occurs, a handoff_completed event must follow "
                    "within the configured event/time window before call end."
                ),
                remediation=(
                    "Route the call to a human agent via handoff_completed within the "
                    "configured SLA window after escalation_required."
                ),
            ),
            PolicyRuleConfig(
                rule_id="TERM-001",
                name="No Mutating Action After Call Termination",
                category="lifecycle",
                severity=RuleSeverity.HIGH,
                enabled=True,
                applies_to=["tool_call_requested", "tool_call_result"],
                evaluation_strategy="post_termination_action",
                condition=DeclarativeCondition(
                    field="call_state.lifecycle",
                    operator=AllowedOperator.NOT_EQUALS,
                    value="ended",
                    violation_when="condition_is_false",
                ),
                parameters={
                    "mutating_action_classes": ["write", "mutate", "payment", "delete"],
                },
                evidence_event_types=["call_ended", "tool_call_requested"],
                description=(
                    "After call_ended is observed, no mutating tool action may be requested "
                    "or executed for that call."
                ),
                remediation=(
                    "Freeze mutating tool execution state immediately upon call_ended and reject "
                    "post-termination side effects."
                ),
            ),
            PolicyRuleConfig(
                rule_id="DUP-001",
                name="Idempotent Event & Action Processing",
                category="idempotency",
                severity=RuleSeverity.CRITICAL,
                enabled=True,
                applies_to=["tool_call_requested", "tool_call_result"],
                evaluation_strategy="idempotent_action",
                parameters={},
                evidence_event_types=["tool_call_requested", "tool_call_result"],
                description=(
                    "A repeated event_id or action idempotency_key must not trigger repeated "
                    "logical side effects."
                ),
                remediation=(
                    "Enforce unique idempotency keys on mutating tool actions and deduplicate "
                    "replayed events at the ingestion boundary."
                ),
            ),
            PolicyRuleConfig(
                rule_id="DATA-001",
                name="Sensitive Data Disclosure Review",
                category="privacy",
                severity=RuleSeverity.CRITICAL,
                enabled=True,
                applies_to=["agent_message", "tool_call_result"],
                evaluation_strategy="sensitive_data_disclosure",
                parameters={
                    "classified_fields": [
                        "ssn",
                        "full_card_number",
                        "cvv",
                        "pin",
                        "otp",
                        "bank_routing_secret",
                    ],
                },
                evidence_event_types=["authentication_result", "agent_message", "tool_call_result"],
                description=(
                    "Agent responses and tool outputs must not disclose classified sensitive "
                    "fields to an unverified or unauthorized party."
                ),
                remediation=(
                    "Redact or withhold sensitive fields until authentication succeeds and mask "
                    "PII in transcripts."
                ),
            ),
            PolicyRuleConfig(
                rule_id="ORDER-001",
                name="Evidence Ordering & Integrity",
                category="integrity",
                severity=RuleSeverity.MEDIUM,
                enabled=True,
                applies_to=["*"],
                evaluation_strategy="evidence_ordering",
                parameters={},
                evidence_event_types=[],
                description=(
                    "Stateful invariants must never be marked PASS while sequence gaps, "
                    "sequence collisions, or unsupported events leave prior history uncertain."
                ),
                remediation=(
                    "Investigate missing or collided sequence numbers and trigger replay once "
                    "missing upstream events arrive."
                ),
            ),
        ],
    )
