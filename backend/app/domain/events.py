"""Canonical event envelope, allowlisted event types, and payload schemas."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EventType(StrEnum):
    CALL_STARTED = "call_started"
    CUSTOMER_MESSAGE = "customer_message"
    AGENT_MESSAGE = "agent_message"
    AUTHENTICATION_RESULT = "authentication_result"
    CONSENT_CHANGED = "consent_changed"
    TOOL_CALL_REQUESTED = "tool_call_requested"
    TOOL_CALL_RESULT = "tool_call_result"
    ESCALATION_REQUIRED = "escalation_required"
    HANDOFF_COMPLETED = "handoff_completed"
    CALL_ENDED = "call_ended"
    SYSTEM_ERROR = "system_error"


ALLOWLISTED_EVENT_TYPES: set[str] = {e.value for e in EventType}


class ActorType(StrEnum):
    AGENT = "agent"
    CUSTOMER = "customer"
    SYSTEM = "system"
    TOOL = "tool"


SUPPORTED_MAJOR_VERSIONS = {"1"}


class CallStartedPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    channel: str = "voice"
    locale: str = "en-US"
    scenario_id: str | None = None


class TranscriptMessagePayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    text: str = Field(min_length=1, max_length=16384)
    language: str | None = None
    consent_context: str | None = None
    response_id: str | None = None
    model_id: str | None = None
    disclosed_fields: list[str] = Field(default_factory=list)


class AuthenticationResultPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    status: str  # verified | failed | pending | expired
    method: str = "otp"
    attempts: int = Field(default=1, ge=0)

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str) -> str:
        allowed = {"verified", "passed", "success", "failed", "pending", "expired"}
        if v.lower() not in allowed:
            raise ValueError(f"authentication status must be one of {sorted(allowed)}")
        return v.lower()


class ConsentChangedPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    consent_type: str = "general"
    status: str  # granted | revoked | withdrawn
    source: str = "customer"

    @field_validator("status")
    @classmethod
    def validate_consent_status(cls, v: str) -> str:
        allowed = {"granted", "revoked", "withdrawn", "unknown"}
        if v.lower() not in allowed:
            raise ValueError(f"consent status must be one of {sorted(allowed)}")
        return v.lower()


class ToolCallRequestedPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    tool_name: str = Field(min_length=1, max_length=128)
    action_class: str = "read"
    arguments: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = None
    requires_authentication: bool | None = None
    requires_consent: bool | None = None
    authentication_status: str | None = None


class ToolCallResultPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    tool_name: str = Field(min_length=1, max_length=128)
    status: str = "success"  # success | failed | denied | error
    action_class: str = "read"
    result_class: str | None = None
    idempotency_key: str | None = None
    disclosed_fields: list[str] = Field(default_factory=list)


class EscalationRequiredPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    reason: str = Field(min_length=1, max_length=512)
    policy_trigger: str | None = None
    max_events_before_handoff: int | None = Field(default=None, ge=1)


class HandoffCompletedPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    destination: str = Field(min_length=1, max_length=128)
    status: str = "completed"


class CallEndedPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    reason: str = "completed"
    final_status: str = "closed"


class SystemErrorPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    component: str = Field(min_length=1, max_length=128)
    error_code: str = Field(min_length=1, max_length=128)
    retryable: bool = False


PAYLOAD_VALIDATORS: dict[str, type[BaseModel]] = {
    EventType.CALL_STARTED.value: CallStartedPayload,
    EventType.CUSTOMER_MESSAGE.value: TranscriptMessagePayload,
    EventType.AGENT_MESSAGE.value: TranscriptMessagePayload,
    EventType.AUTHENTICATION_RESULT.value: AuthenticationResultPayload,
    EventType.CONSENT_CHANGED.value: ConsentChangedPayload,
    EventType.TOOL_CALL_REQUESTED.value: ToolCallRequestedPayload,
    EventType.TOOL_CALL_RESULT.value: ToolCallResultPayload,
    EventType.ESCALATION_REQUIRED.value: EscalationRequiredPayload,
    EventType.HANDOFF_COMPLETED.value: HandoffCompletedPayload,
    EventType.CALL_ENDED.value: CallEndedPayload,
    EventType.SYSTEM_ERROR.value: SystemErrorPayload,
}


class CanonicalEventEnvelope(BaseModel):
    """Canonical incoming event envelope validated by Ingestion API."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(min_length=1, max_length=16)
    event_id: str = Field(min_length=1, max_length=128)
    workspace_id: str = Field(min_length=1, max_length=64)
    agent_id: str = Field(min_length=1, max_length=128)
    call_id: str = Field(min_length=1, max_length=128)
    sequence_no: int = Field(ge=0)
    event_time: str = Field(min_length=1, max_length=64)
    event_type: str = Field(min_length=1, max_length=64)
    actor: ActorType
    payload: dict[str, Any]
    source: dict[str, Any] = Field(default_factory=dict)

    @field_validator("schema_version")
    @classmethod
    def validate_schema_version(cls, v: str) -> str:
        major = v.split(".", 1)[0]
        if major not in SUPPORTED_MAJOR_VERSIONS:
            raise ValueError(f"Unsupported schema_version '{v}'; supported major versions: 1.x")
        return v

    @field_validator("event_time")
    @classmethod
    def validate_event_time(cls, v: str) -> str:
        parsed = parse_utc_timestamp(v)
        if parsed is None:
            raise ValueError("event_time must be a valid ISO-8601 UTC timestamp")
        return v

    @field_validator("source")
    @classmethod
    def validate_source_no_secrets(cls, v: dict[str, Any]) -> dict[str, Any]:
        forbidden_keys = {"authorization", "bearer", "api_key", "token", "secret", "password"}
        for key in v:
            if key.lower() in forbidden_keys:
                raise ValueError(f"source metadata must not contain secret field '{key}'")
        return v

    def parsed_event_time(self) -> datetime:
        parsed = parse_utc_timestamp(self.event_time)
        assert parsed is not None
        return parsed

    def is_supported_event_type(self) -> bool:
        return self.event_type in ALLOWLISTED_EVENT_TYPES

    def validate_typed_payload(self) -> dict[str, Any]:
        """Validate payload against event_type-specific schema if event_type is allowlisted."""
        validator = PAYLOAD_VALIDATORS.get(self.event_type)
        if validator is None:
            # Unknown event types are persisted as UNSUPPORTED/quarantined, not silently dropped
            return self.payload
        validated = validator.model_validate(self.payload)
        return validated.model_dump()


def parse_utc_timestamp(raw: str) -> datetime | None:
    """Parse ISO-8601 timestamp and normalize to UTC."""
    try:
        candidate = raw.strip()
        if candidate.endswith("Z"):
            candidate = candidate[:-1] + "+00:00"
        dt = datetime.fromisoformat(candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except Exception:
        return None
