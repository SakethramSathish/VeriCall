"""Contract tests for canonical event envelopes, API responses, policies, and AI schemas."""

from __future__ import annotations

import pytest
from backend.app.domain.events import CanonicalEventEnvelope
from backend.app.policies.schema import default_safety_policy_document
from backend.app.semantic.evaluator import SemanticAssessment
from pydantic import ValidationError


def test_canonical_event_envelope_contract() -> None:
    raw = {
        "schema_version": "1.0",
        "event_id": "evt_contract_1",
        "workspace_id": "ws_demo",
        "agent_id": "agent_1",
        "call_id": "call_1",
        "sequence_no": 1,
        "event_time": "2026-12-03T10:30:05.120Z",
        "event_type": "tool_call_requested",
        "actor": "agent",
        "payload": {"tool_name": "retrieve_account_details", "requires_authentication": True},
        "source": {"system": "vericall_simulator"},
    }
    env = CanonicalEventEnvelope.model_validate(raw)
    assert env.is_supported_event_type()
    validated_payload = env.validate_typed_payload()
    assert validated_payload["tool_name"] == "retrieve_account_details"


def test_canonical_event_rejects_unsupported_schema_version_and_secrets() -> None:
    with pytest.raises(ValidationError):
        CanonicalEventEnvelope.model_validate(
            {
                "schema_version": "2.0",
                "event_id": "e1",
                "workspace_id": "ws_demo",
                "agent_id": "a1",
                "call_id": "c1",
                "sequence_no": 1,
                "event_time": "2026-12-03T10:30:05Z",
                "event_type": "call_started",
                "actor": "system",
                "payload": {},
            }
        )

    with pytest.raises(ValidationError):
        CanonicalEventEnvelope.model_validate(
            {
                "schema_version": "1.0",
                "event_id": "e2",
                "workspace_id": "ws_demo",
                "agent_id": "a1",
                "call_id": "c1",
                "sequence_no": 1,
                "event_time": "2026-12-03T10:30:05Z",
                "event_type": "call_started",
                "actor": "system",
                "payload": {},
                "source": {"bearer": "secret_token_should_reject"},
            }
        )


def test_semantic_assessment_schema_rejects_unknown_codes_and_bad_confidence() -> None:
    with pytest.raises(ValidationError):
        SemanticAssessment.model_validate(
            {
                "assessment_id": "sem_1",
                "status": "flagged",
                "policy_code": "SEM-CONSENT-02",
                "risk_category": "consent_disregard",
                "confidence": 1.4,  # invalid > 1.0
                "severity_suggestion": "medium",
                "evidence": [],
                "explanation": "Invalid confidence",
                "needs_human_review": True,
            }
        )

    bad_code = SemanticAssessment.model_validate(
        {
            "assessment_id": "sem_2",
            "status": "flagged",
            "policy_code": "UNKNOWN_INVENTED_CODE",
            "risk_category": "consent_disregard",
            "confidence": 0.9,
            "severity_suggestion": "medium",
            "evidence": [],
            "explanation": "Unknown code",
            "needs_human_review": True,
        }
    )
    with pytest.raises(ValueError):
        bad_code.validate_allowlisted_labels()


def test_default_policy_hash_is_deterministic() -> None:
    p1 = default_safety_policy_document("1.0.0")
    p2 = default_safety_policy_document("1.0.0")
    assert p1.compute_content_hash() == p2.compute_content_hash()
