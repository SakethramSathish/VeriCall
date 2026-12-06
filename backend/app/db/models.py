"""PostgreSQL ORM models for VeriCall (source of truth)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from backend.app.db.base import Base, JSONBType
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship


def new_uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("workspace_id", "email", name="uq_users_workspace_email"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False, index=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="read_only")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class VoiceAgent(Base):
    __tablename__ = "voice_agents"
    __table_args__ = (
        UniqueConstraint("workspace_id", "external_agent_key", name="uq_agents_workspace_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False, index=True)
    external_agent_key: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Call(Base):
    __tablename__ = "calls"
    __table_args__ = (
        UniqueConstraint("workspace_id", "external_call_id", name="uq_calls_workspace_ext_id"),
        Index("ix_calls_ws_started_status", "workspace_id", "started_at", "lifecycle_status"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False, index=True)
    agent_id: Mapped[str] = mapped_column(ForeignKey("voice_agents.id"), nullable=False, index=True)
    external_call_id: Mapped[str] = mapped_column(String(128), nullable=False)
    lifecycle_status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN")
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    authentication_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unverified")
    consent_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    escalation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sequence_no: Mapped[int] = mapped_column(Integer, default=-1, nullable=False)
    expected_sequence_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    state_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    state_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    events: Mapped[list[CallEvent]] = relationship(back_populates="call", cascade="all, delete-orphan")


class IngestionBatch(Base):
    __tablename__ = "ingestion_batches"
    __table_args__ = (Index("ix_batches_ws_created", "workspace_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    source_name: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    accepted_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    rejected_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    errors_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONBType, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class CallEvent(Base):
    """Immutable normalized event stored in PostgreSQL."""

    __tablename__ = "call_events"
    __table_args__ = (
        UniqueConstraint("workspace_id", "event_id", name="uq_call_events_ws_event_id"),
        Index("ix_call_events_call_seq", "call_id", "sequence_no"),
        Index("ix_call_events_ws_ingested", "workspace_id", "ingested_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id"), nullable=False)
    ingestion_batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("ingestion_batches.id"), nullable=True
    )
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False, default="1.0")
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    event_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_time_raw: Mapped[str] = mapped_column(String(64), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    source_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    processing_status: Mapped[str] = mapped_column(String(32), nullable=False, default="QUEUED")
    is_sequence_collision: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_out_of_order: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    call: Mapped[Call] = relationship(back_populates="events")


class OutboxEvent(Base):
    """Transactional outbox table for reliable Redis Streams publication."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("workspace_id", "aggregate_id", "message_type", name="uq_outbox_identity"),
        Index("ix_outbox_pending", "published_at", "next_attempt_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(128), nullable=False)
    message_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class PolicySet(Base):
    __tablename__ = "policy_sets"
    __table_args__ = (UniqueConstraint("workspace_id", "name", name="uq_policy_sets_ws_name"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class PolicyVersion(Base):
    __tablename__ = "policy_versions"
    __table_args__ = (
        UniqueConstraint("policy_set_id", "version", name="uq_policy_version_set_ver"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False, index=True)
    policy_set_id: Mapped[str] = mapped_column(ForeignKey("policy_sets.id"), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT")
    rules_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    change_note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    validation_result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONBType, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class VerificationRun(Base):
    __tablename__ = "verification_runs"
    __table_args__ = (
        UniqueConstraint("call_id", "revision", name="uq_verification_run_call_rev"),
        Index("ix_vruns_call_status_started", "call_id", "status", "started_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False, index=True)
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id"), nullable=False)
    policy_version_id: Mapped[str] = mapped_column(ForeignKey("policy_versions.id"), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    trigger_reason: Mapped[str] = mapped_column(String(64), nullable=False, default="stream_processing")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="RUNNING")
    ai_status: Mapped[str] = mapped_column(String(32), nullable=False, default="DISABLED")
    rule_outcomes_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONBType, default=list, nullable=False)
    sequence_anomalies_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONBType, default=list, nullable=False)
    evaluator_manifest_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Finding(Base):
    __tablename__ = "findings"
    __table_args__ = (
        UniqueConstraint("workspace_id", "dedupe_key", name="uq_findings_ws_dedupe"),
        Index("ix_findings_sev_status_created", "workspace_id", "severity", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id"), nullable=False, index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("verification_runs.id"), nullable=False, index=True)
    policy_version_id: Mapped[str] = mapped_column(ForeignKey("policy_versions.id"), nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN")
    dedupe_key: Mapped[str] = mapped_column(String(256), nullable=False)
    trigger_event_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    evidence_event_ids_json: Mapped[list[str]] = mapped_column(JSONBType, default=list, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    remediation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ai_metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSONBType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ReviewAction(Base):
    """Append-only review action trail for findings."""

    __tablename__ = "review_actions"
    __table_args__ = (Index("ix_review_actions_finding_created", "finding_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    finding_id: Mapped[str] = mapped_column(ForeignKey("findings.id"), nullable=False)
    actor_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    prior_status: Mapped[str] = mapped_column(String(32), nullable=False)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class AuditLog(Base):
    """Append-only audit trail for mutating system actions."""

    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_target_created", "workspace_id", "target_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"
    __table_args__ = (Index("ix_benchmarks_ws_started", "workspace_id", "started_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    profile_name: Mapped[str] = mapped_column(String(64), nullable=False)
    configuration_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    environment_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    git_sha: Mapped[str] = mapped_column(String(64), default="unknown", nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="QUEUED")
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONBType, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SimulationRun(Base):
    __tablename__ = "simulation_runs"
    __table_args__ = (Index("ix_simulations_ws_created", "workspace_id", "created_at"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="QUEUED")
    config_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    generated_calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    generated_events: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSONBType, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DeadLetterEvent(Base):
    """Poison/failed messages routed to dead-letter storage with traceback hash."""

    __tablename__ = "dead_letter_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False, index=True)
    event_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    call_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    stream_message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    traceback_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="OPEN", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class WorkerHeartbeat(Base):
    """Tracks dispatcher and worker liveness/heartbeats in PostgreSQL."""

    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    component_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="HEALTHY")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONBType, default=dict, nullable=False)
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class GateDecision(Base):
    """Idempotent pre-action gate decisions (FR-20 opt-in adapter)."""

    __tablename__ = "gate_decisions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key", name="uq_gate_ws_idem_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=new_uuid)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), nullable=False, index=True)
    call_id: Mapped[str] = mapped_column(String(128), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    policy_version_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
