"""Structured event ingestion, validation, normalization, and transactional outbox insertion."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from typing import Any

from backend.app.core.config import Settings, get_settings
from backend.app.core.security import redact_dict
from backend.app.db.models import (
    AuditLog,
    Call,
    CallEvent,
    IngestionBatch,
    OutboxEvent,
    VoiceAgent,
    Workspace,
    new_uuid,
    utcnow,
)
from backend.app.domain.events import ALLOWLISTED_EVENT_TYPES, CanonicalEventEnvelope
from backend.app.observability.logging import get_logger
from backend.app.observability.metrics import duplicate_events_total, events_received_total
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

logger = get_logger(__name__)


@dataclass
class IngestSingleResult:
    event_id: str
    call_id: str
    processing_state: str
    duplicate: bool
    sequence_collision: bool


@dataclass
class BatchIngestResult:
    batch_id: str
    status: str
    accepted_count: int
    rejected_count: int
    duplicate_count: int
    processing_state: str
    errors: list[dict[str, Any]]


def ensure_workspace_and_agent(
    db: Session,
    workspace_id: str,
    external_agent_key: str,
) -> VoiceAgent:
    """Ensure workspace and voice agent exist; create agent if newly seen in authorized workspace."""
    ws = db.get(Workspace, workspace_id)
    if ws is None:
        ws = Workspace(id=workspace_id, name=f"Workspace {workspace_id}")
        db.add(ws)
        db.flush()

    stmt = select(VoiceAgent).where(
        VoiceAgent.workspace_id == workspace_id,
        VoiceAgent.external_agent_key == external_agent_key,
    )
    agent = db.execute(stmt).scalar_one_or_none()
    if agent is None:
        agent = VoiceAgent(
            workspace_id=workspace_id,
            external_agent_key=external_agent_key,
            name=external_agent_key.replace("_", " ").title(),
            config_json={"auto_registered": True},
        )
        db.add(agent)
        db.flush()
    return agent


def ensure_call_record(
    db: Session,
    workspace_id: str,
    agent_id: str,
    external_call_id: str,
    event_time,
) -> Call:
    """Fetch or create call session row atomically."""
    stmt = select(Call).where(
        Call.workspace_id == workspace_id,
        Call.external_call_id == external_call_id,
    )
    call = db.execute(stmt).scalar_one_or_none()
    if call is None:
        try:
            with db.begin_nested():
                call = Call(
                    workspace_id=workspace_id,
                    agent_id=agent_id,
                    external_call_id=external_call_id,
                    lifecycle_status="OPEN",
                    verification_status="PENDING",
                    started_at=event_time,
                    last_sequence_no=-1,
                    expected_sequence_no=1,
                )
                db.add(call)
                db.flush()
        except IntegrityError:
            call = db.execute(stmt).scalar_one()
    return call


def ingest_single_event(
    db: Session,
    raw_event: dict[str, Any],
    *,
    authenticated_workspace_id: str,
    actor_id: str,
    request_id: str,
    ingestion_batch_id: str | None = None,
    settings: Settings | None = None,
    record_audit: bool = True,
) -> IngestSingleResult:
    """Validate, normalize, and store one event + outbox message in a single DB transaction."""
    cfg = settings or get_settings()

    # Enforce payload byte size limit
    serialized_bytes = len(json.dumps(raw_event, default=str).encode("utf-8"))
    if serialized_bytes > cfg.vericall_max_payload_bytes:
        raise ValueError(
            f"Event payload size {serialized_bytes} exceeds limit {cfg.vericall_max_payload_bytes}"
        )

    envelope = CanonicalEventEnvelope.model_validate(raw_event)
    if envelope.workspace_id != authenticated_workspace_id:
        raise PermissionError(
            f"Event workspace_id '{envelope.workspace_id}' does not match caller workspace"
        )

    validated_payload = envelope.validate_typed_payload()
    is_supported = envelope.event_type in ALLOWLISTED_EVENT_TYPES
    initial_processing_status = "QUEUED" if is_supported else "UNSUPPORTED"

    # Check idempotency fast-path; DB unique constraint enforces safety under concurrency
    existing = db.execute(
        select(CallEvent).where(
            CallEvent.workspace_id == envelope.workspace_id,
            CallEvent.event_id == envelope.event_id,
        )
    ).scalar_one_or_none()

    if existing is not None:
        duplicate_events_total.labels(workspace_id=envelope.workspace_id).inc()
        events_received_total.labels(
            workspace_id=envelope.workspace_id,
            event_type=envelope.event_type,
            status="duplicate",
        ).inc()
        call_obj = db.get(Call, existing.call_id)
        return IngestSingleResult(
            event_id=existing.event_id,
            call_id=call_obj.external_call_id if call_obj else envelope.call_id,
            processing_state=existing.processing_status.lower(),
            duplicate=True,
            sequence_collision=existing.is_sequence_collision,
        )

    agent = ensure_workspace_and_agent(db, envelope.workspace_id, envelope.agent_id)
    parsed_time = envelope.parsed_event_time()
    call = ensure_call_record(db, envelope.workspace_id, agent.id, envelope.call_id, parsed_time)

    # Check sequence collision (same call_id and sequence_no, different event_id)
    colliding = db.execute(
        select(CallEvent.id).where(
            CallEvent.call_id == call.id,
            CallEvent.sequence_no == envelope.sequence_no,
            CallEvent.event_id != envelope.event_id,
        )
    ).first()
    is_collision = colliding is not None

    event_row = CallEvent(
        workspace_id=envelope.workspace_id,
        call_id=call.id,
        ingestion_batch_id=ingestion_batch_id,
        event_id=envelope.event_id,
        schema_version=envelope.schema_version,
        sequence_no=envelope.sequence_no,
        event_time=parsed_time,
        event_time_raw=envelope.event_time,
        event_type=envelope.event_type,
        actor=envelope.actor.value,
        payload_json=validated_payload,
        source_json=redact_dict(envelope.source),
        processing_status=initial_processing_status,
        is_sequence_collision=is_collision,
        is_out_of_order=False,
    )

    try:
        with db.begin_nested():
            db.add(event_row)
            db.flush()
    except IntegrityError:
        # Concurrent duplicate delivery won the race -> return existing idempotently
        existing_race = db.execute(
            select(CallEvent).where(
                CallEvent.workspace_id == envelope.workspace_id,
                CallEvent.event_id == envelope.event_id,
            )
        ).scalar_one()
        duplicate_events_total.labels(workspace_id=envelope.workspace_id).inc()
        events_received_total.labels(
            workspace_id=envelope.workspace_id,
            event_type=envelope.event_type,
            status="duplicate",
        ).inc()
        return IngestSingleResult(
            event_id=existing_race.event_id,
            call_id=envelope.call_id,
            processing_state=existing_race.processing_status.lower(),
            duplicate=True,
            sequence_collision=existing_race.is_sequence_collision,
        )

    # Insert transactional outbox row in the same DB transaction
    outbox_row = OutboxEvent(
        workspace_id=envelope.workspace_id,
        aggregate_id=envelope.event_id,
        message_type="call_event.verify",
        payload_json={
            "workspace_id": envelope.workspace_id,
            "call_db_id": call.id,
            "external_call_id": envelope.call_id,
            "event_db_id": event_row.id,
            "event_id": envelope.event_id,
            "sequence_no": envelope.sequence_no,
            "event_type": envelope.event_type,
            "ingested_at": utcnow().isoformat(),
        },
        status="PENDING",
    )
    db.add(outbox_row)

    if record_audit:
        db.add(
            AuditLog(
                workspace_id=envelope.workspace_id,
                actor_id=actor_id,
                action="event.ingested",
                target_type="call_event",
                target_id=envelope.event_id,
                request_id=request_id,
                metadata_json={
                    "call_id": envelope.call_id,
                    "event_type": envelope.event_type,
                    "sequence_no": envelope.sequence_no,
                    "unsupported": not is_supported,
                    "sequence_collision": is_collision,
                },
            )
        )

    events_received_total.labels(
        workspace_id=envelope.workspace_id,
        event_type=envelope.event_type,
        status="accepted" if is_supported else "unsupported",
    ).inc()

    return IngestSingleResult(
        event_id=envelope.event_id,
        call_id=envelope.call_id,
        processing_state=initial_processing_status.lower(),
        duplicate=False,
        sequence_collision=is_collision,
    )


def _format_validation_error(row_index: int, exc: Exception) -> dict[str, Any]:
    if isinstance(exc, ValidationError):
        errs = exc.errors()
        first: dict[str, Any] = dict(errs[0]) if errs else {}
        loc = ".".join(str(p) for p in first.get("loc", [])) or "envelope"
        msg = str(first.get("msg", "validation error"))
        code = "INVALID_TIMESTAMP" if "event_time" in loc else "VALIDATION_ERROR"
        if "missing" in str(first.get("type", "")):
            code = f"MISSING_{loc.upper()}"
        return {"row": row_index, "code": code, "field": loc, "reason": msg}
    return {"row": row_index, "code": "INVALID_EVENT", "field": "row", "reason": str(exc)}


def ingest_batch_events(
    db: Session,
    raw_events: list[dict[str, Any]],
    *,
    authenticated_workspace_id: str,
    actor_id: str,
    request_id: str,
    source_name: str = "api_batch",
    settings: Settings | None = None,
) -> BatchIngestResult:
    """Ingest a batch of events, accepting valid rows and quarantining invalid rows with errors."""
    cfg = settings or get_settings()
    if len(raw_events) > cfg.vericall_max_batch_events:
        raise ValueError(
            f"Batch size {len(raw_events)} exceeds maximum {cfg.vericall_max_batch_events}"
        )

    batch_id = new_uuid()
    ws = db.get(Workspace, authenticated_workspace_id)
    if ws is None:
        db.add(Workspace(id=authenticated_workspace_id, name=f"Workspace {authenticated_workspace_id}"))
        db.flush()

    batch = IngestionBatch(
        id=batch_id,
        workspace_id=authenticated_workspace_id,
        source_name=source_name,
        status="processing",
    )
    db.add(batch)
    db.flush()

    accepted = 0
    duplicates = 0
    errors: list[dict[str, Any]] = []

    for idx, item in enumerate(raw_events, start=1):
        if not isinstance(item, dict):
            errors.append({"row": idx, "code": "INVALID_ROW", "field": "row", "reason": "Must be object"})
            continue
        try:
            res = ingest_single_event(
                db,
                item,
                authenticated_workspace_id=authenticated_workspace_id,
                actor_id=actor_id,
                request_id=request_id,
                ingestion_batch_id=batch_id,
                settings=cfg,
                record_audit=False,
            )
            accepted += 1
            if res.duplicate:
                duplicates += 1
        except Exception as exc:
            errors.append(_format_validation_error(idx, exc))

    rejected = len(errors)
    if accepted > 0 and rejected > 0:
        status = "accepted_with_errors"
        batch_status = "completed_with_errors"
    elif accepted > 0:
        status = "accepted"
        batch_status = "queued"
    else:
        status = "rejected"
        batch_status = "failed"

    batch.status = batch_status
    batch.accepted_count = accepted
    batch.rejected_count = rejected
    batch.errors_json = errors[:500]  # bounded error log

    db.add(
        AuditLog(
            workspace_id=authenticated_workspace_id,
            actor_id=actor_id,
            action="batch.ingested",
            target_type="ingestion_batch",
            target_id=batch_id,
            request_id=request_id,
            metadata_json={
                "source_name": source_name,
                "accepted_count": accepted,
                "rejected_count": rejected,
                "duplicate_count": duplicates,
            },
        )
    )

    return BatchIngestResult(
        batch_id=batch_id,
        status=status,
        accepted_count=accepted,
        rejected_count=rejected,
        duplicate_count=duplicates,
        processing_state="queued" if accepted > 0 else "rejected",
        errors=errors,
    )


def parse_trace_file(filename: str, content: bytes) -> list[dict[str, Any]]:
    """Parse JSONL or CSV trace file safely into raw event dicts."""
    lower = filename.lower()
    text = content.decode("utf-8", errors="replace")

    if lower.endswith(".jsonl") or lower.endswith(".ndjson"):
        rows: list[dict[str, Any]] = []
        for idx, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
                if not isinstance(parsed, dict):
                    rows.append({"__parse_error__": f"Line {idx} must be a JSON object"})
                else:
                    rows.append(parsed)
            except json.JSONDecodeError as exc:
                rows.append({"__parse_error__": f"Line {idx} invalid JSON: {exc.msg}"})
        return rows

    if lower.endswith(".json"):
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [r if isinstance(r, dict) else {"__parse_error__": "Item must be object"} for r in parsed]
        if isinstance(parsed, dict):
            return [parsed]
        raise ValueError("JSON upload must be an object or array of event objects")

    if lower.endswith(".csv"):
        reader = csv.DictReader(io.StringIO(text))
        rows = []
        for idx, row in enumerate(reader, start=1):
            try:
                payload_val = json.loads(row["payload"]) if row.get("payload") else {}
                source_val = json.loads(row["source"]) if row.get("source") else {}
                seq_val = int(row["sequence_no"]) if row.get("sequence_no") not in (None, "") else -1
                rows.append(
                    {
                        "schema_version": row.get("schema_version", "1.0"),
                        "event_id": row.get("event_id", ""),
                        "workspace_id": row.get("workspace_id", ""),
                        "agent_id": row.get("agent_id", ""),
                        "call_id": row.get("call_id", ""),
                        "sequence_no": seq_val,
                        "event_time": row.get("event_time", ""),
                        "event_type": row.get("event_type", ""),
                        "actor": row.get("actor", ""),
                        "payload": payload_val,
                        "source": source_val,
                    }
                )
            except Exception as exc:
                rows.append({"__parse_error__": f"CSV row {idx} parse error: {exc}"})
        return rows

    raise ValueError("Unsupported trace file format. Supported: .jsonl, .ndjson, .json, .csv")
