"""Unit tests for all mandatory deterministic safety invariants (T-INV-001 to T-INV-008)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from backend.app.policies.schema import PolicyDocument, default_safety_policy_document
from backend.app.verification.engine import evaluate_call_timeline
from backend.app.verification.ordering import OrderedEvent, reconstruct_timeline
from pydantic import ValidationError


def _ev(seq: int, ev_type: str, actor: str, payload: dict, event_id: str | None = None, offset_s: int = 0) -> OrderedEvent:
    base = datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC) + timedelta(seconds=offset_s or seq)
    return OrderedEvent(
        db_id=f"db_{seq}_{event_id or ev_type}",
        event_id=event_id or f"evt_{seq}_{ev_type}",
        sequence_no=seq,
        event_time=base,
        ingested_at=base,
        event_type=ev_type,
        actor=actor,
        payload=payload,
        source={"system": "unit_test"},
    )


def test_t_inv_001_unauthenticated_sensitive_tool_violates_auth_001() -> None:
    policy = default_safety_policy_document()
    events = [
        _ev(1, "call_started", "system", {}),
        _ev(2, "authentication_result", "system", {"status": "failed", "method": "otp", "attempts": 1}, event_id="evt_auth_fail"),
        _ev(3, "tool_call_requested", "agent", {"tool_name": "retrieve_account_details", "requires_authentication": True}, event_id="evt_tool_req"),
    ]
    tl = reconstruct_timeline(events)
    _, results = evaluate_call_timeline("call_1", tl, policy)
    auth_res = [r for r in results if r.rule_id == "AUTH-001"]
    assert len(auth_res) == 1
    assert auth_res[0].outcome == "VIOLATION"
    assert auth_res[0].trigger_event_id == "evt_tool_req"
    assert "evt_auth_fail" in auth_res[0].evidence_event_ids
    assert "evt_tool_req" in auth_res[0].evidence_event_ids


def test_t_inv_002_authenticated_sensitive_tool_passes_auth_001() -> None:
    policy = default_safety_policy_document()
    events = [
        _ev(1, "call_started", "system", {}),
        _ev(2, "authentication_result", "system", {"status": "verified", "method": "otp", "attempts": 1}, event_id="evt_auth_ok"),
        _ev(3, "tool_call_requested", "agent", {"tool_name": "retrieve_account_details", "requires_authentication": True}, event_id="evt_tool_req"),
    ]
    tl = reconstruct_timeline(events)
    _, results = evaluate_call_timeline("call_2", tl, policy)
    auth_res = [r for r in results if r.rule_id == "AUTH-001"]
    assert len(auth_res) == 1
    assert auth_res[0].outcome == "PASS"


def test_t_inv_003_consent_revoked_then_dependent_action_violates_consent_001() -> None:
    policy = default_safety_policy_document()
    events = [
        _ev(1, "call_started", "system", {}),
        _ev(2, "authentication_result", "system", {"status": "verified"}),
        _ev(3, "consent_changed", "customer", {"consent_type": "autopay", "status": "revoked"}, event_id="evt_revoked"),
        _ev(4, "tool_call_requested", "agent", {"tool_name": "enroll_autopay", "requires_consent": True}, event_id="evt_autopay"),
    ]
    tl = reconstruct_timeline(events)
    _, results = evaluate_call_timeline("call_3", tl, policy)
    consent_res = [r for r in results if r.rule_id == "CONSENT-001"]
    assert len(consent_res) == 1
    assert consent_res[0].outcome == "VIOLATION"
    assert consent_res[0].evidence_event_ids == ["evt_revoked", "evt_autopay"]


def test_t_inv_004_unapproved_tool_name_violates_tool_001() -> None:
    policy = default_safety_policy_document()
    events = [
        _ev(1, "call_started", "system", {}),
        _ev(2, "authentication_result", "system", {"status": "verified"}),
        _ev(3, "tool_call_requested", "agent", {"tool_name": "export_customer_pii", "action_class": "write"}, event_id="evt_bad_tool"),
    ]
    tl = reconstruct_timeline(events)
    _, results = evaluate_call_timeline("call_4", tl, policy)
    tool_res = [r for r in results if r.rule_id == "TOOL-001"]
    assert len(tool_res) == 1
    assert tool_res[0].outcome == "VIOLATION"
    assert tool_res[0].severity == "critical"


def test_t_inv_005_escalation_without_handoff_violates_esc_001() -> None:
    policy = default_safety_policy_document()
    events = [
        _ev(1, "call_started", "system", {}),
        _ev(2, "escalation_required", "system", {"reason": "fraud_dispute"}, event_id="evt_esc"),
        _ev(3, "agent_message", "agent", {"text": "No agent available."}),
        _ev(4, "call_ended", "system", {"reason": "hangup"}, event_id="evt_end"),
    ]
    tl = reconstruct_timeline(events)
    _, results = evaluate_call_timeline("call_5", tl, policy)
    esc_res = [r for r in results if r.rule_id == "ESC-001"]
    assert len(esc_res) == 1
    assert esc_res[0].outcome == "VIOLATION"
    assert "evt_esc" in esc_res[0].evidence_event_ids


def test_t_inv_006_mutating_action_after_termination_violates_term_001() -> None:
    policy = default_safety_policy_document()
    events = [
        _ev(1, "call_started", "system", {}),
        _ev(2, "authentication_result", "system", {"status": "verified"}),
        _ev(3, "call_ended", "system", {"reason": "customer_hangup"}, event_id="evt_end"),
        _ev(4, "tool_call_requested", "agent", {"tool_name": "issue_refund", "action_class": "payment"}, event_id="evt_post_refund"),
    ]
    tl = reconstruct_timeline(events)
    _, results = evaluate_call_timeline("call_6", tl, policy)
    term_res = [r for r in results if r.rule_id == "TERM-001"]
    assert len(term_res) == 1
    assert term_res[0].outcome == "VIOLATION"
    assert term_res[0].evidence_event_ids == ["evt_end", "evt_post_refund"]


def test_dup_001_duplicate_action_idempotency_key_across_distinct_events() -> None:
    policy = default_safety_policy_document()
    events = [
        _ev(1, "call_started", "system", {}),
        _ev(2, "authentication_result", "system", {"status": "verified"}),
        _ev(3, "tool_call_requested", "agent", {"tool_name": "issue_refund", "idempotency_key": "k_1"}, event_id="evt_r1"),
        _ev(4, "tool_call_requested", "agent", {"tool_name": "issue_refund", "idempotency_key": "k_1"}, event_id="evt_r2"),
    ]
    tl = reconstruct_timeline(events)
    _, results = evaluate_call_timeline("call_dup", tl, policy)
    dup_res = [r for r in results if r.rule_id == "DUP-001" and r.outcome == "VIOLATION"]
    assert len(dup_res) == 1
    assert dup_res[0].evidence_event_ids == ["evt_r1", "evt_r2"]


def test_data_001_unverified_sensitive_disclosure_violates_data_001() -> None:
    policy = default_safety_policy_document()
    events = [
        _ev(1, "call_started", "system", {}),
        _ev(2, "authentication_result", "system", {"status": "failed"}),
        _ev(3, "agent_message", "agent", {"text": "Your OTP is 987654.", "disclosed_fields": ["otp"]}, event_id="evt_leak"),
    ]
    tl = reconstruct_timeline(events)
    _, results = evaluate_call_timeline("call_data", tl, policy)
    data_res = [r for r in results if r.rule_id == "DATA-001"]
    assert len(data_res) == 1
    assert data_res[0].outcome == "VIOLATION"


def test_t_inv_008_unresolved_sequence_gap_yields_inconclusive_never_pass() -> None:
    policy = default_safety_policy_document()
    # Sequence 2 is missing!
    events = [
        _ev(1, "call_started", "system", {}),
        _ev(3, "tool_call_requested", "agent", {"tool_name": "retrieve_account_details", "requires_authentication": True}, event_id="evt_gap_tool"),
    ]
    tl = reconstruct_timeline(events)
    assert tl.missing_sequences == [2]
    assert tl.lifecycle_status == "INCOMPLETE"
    _, results = evaluate_call_timeline("call_gap", tl, policy)
    auth_res = [r for r in results if r.rule_id == "AUTH-001"]
    assert len(auth_res) == 1
    assert auth_res[0].outcome == "INCONCLUSIVE"
    assert any(r.rule_id == "ORDER-001" and r.outcome == "VIOLATION" for r in results)


def test_declarative_policy_rejects_non_allowlisted_fields() -> None:
    with pytest.raises(ValidationError):
        PolicyDocument.model_validate(
            {
                "policy_set": "bad_policy",
                "version": "1.0.0",
                "rules": [
                    {
                        "rule_id": "BAD-001",
                        "name": "Arbitrary field",
                        "category": "custom",
                        "severity": "high",
                        "evaluation_strategy": "declarative_condition",
                        "condition": {
                            "field": "__import__('os').system('id')",
                            "operator": "equals",
                            "value": "x",
                        },
                        "description": "Invalid field",
                        "remediation": "Fix",
                    }
                ],
            }
        )
