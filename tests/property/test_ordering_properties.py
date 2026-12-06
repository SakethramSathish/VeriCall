"""Property-based tests (Hypothesis) proving permutation invariance and no unsafe PASS on gaps."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from backend.app.policies.schema import default_safety_policy_document
from backend.app.verification.engine import evaluate_call_timeline
from backend.app.verification.ordering import OrderedEvent, reconstruct_timeline
from hypothesis import given, settings
from hypothesis import strategies as st


def _make_base_sequence() -> list[OrderedEvent]:
    base = datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC)
    specs = [
        (1, "call_started", "system", {"channel": "voice"}),
        (2, "authentication_result", "system", {"status": "verified", "method": "otp", "attempts": 1}),
        (3, "consent_changed", "customer", {"consent_type": "autopay", "status": "granted"}),
        (4, "tool_call_requested", "agent", {"tool_name": "enroll_autopay", "requires_authentication": True, "requires_consent": True}),
        (5, "call_ended", "system", {"reason": "completed"}),
    ]
    return [
        OrderedEvent(
            db_id=f"db_{seq}",
            event_id=f"evt_prop_{seq}",
            sequence_no=seq,
            event_time=base + timedelta(seconds=seq),
            ingested_at=base + timedelta(seconds=seq),
            event_type=et,
            actor=actor,
            payload=payload,
            source={},
        )
        for seq, et, actor, payload in specs
    ]


@settings(max_examples=50)
@given(st.permutations(list(range(5))))
def test_arrival_order_permutation_never_alters_deterministic_outcomes(perm: list[int]) -> None:
    """Regardless of arrival order, sequence_no reconstruction yields identical rule outcomes."""
    policy = default_safety_policy_document()
    base_events = _make_base_sequence()
    permuted = [base_events[i] for i in perm]

    tl_expected = reconstruct_timeline(base_events)
    _, res_expected = evaluate_call_timeline("call_perm", tl_expected, policy)

    tl_actual = reconstruct_timeline(permuted)
    _, res_actual = evaluate_call_timeline("call_perm", tl_actual, policy)

    assert [(r.rule_id, r.outcome, r.trigger_event_id) for r in res_actual] == [
        (r.rule_id, r.outcome, r.trigger_event_id) for r in res_expected
    ]


@settings(max_examples=30)
@given(omit_seq=st.sampled_from([1, 2, 3]))
def test_missing_prior_event_never_produces_unsafe_pass_on_auth(omit_seq: int) -> None:
    """Omitting any event before a sensitive tool action must NEVER mark AUTH-001 as PASS."""
    policy = default_safety_policy_document()
    events = [ev for ev in _make_base_sequence() if ev.sequence_no != omit_seq]
    tl = reconstruct_timeline(events)
    _, results = evaluate_call_timeline("call_omit", tl, policy)
    auth_outcomes = [r.outcome for r in results if r.rule_id == "AUTH-001"]
    assert auth_outcomes
    assert "PASS" not in auth_outcomes
