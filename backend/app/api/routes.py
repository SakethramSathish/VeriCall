"""Versioned REST API routes under /api/v1 (PRD Section 17)."""

from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from backend.app.benchmarks.runner import BENCHMARK_PROFILES, execute_benchmark_profile
from backend.app.core.config import Settings, get_settings
from backend.app.core.security import (
    Principal,
    Role,
    create_access_token,
    require_permission,
    verify_password,
)
from backend.app.db.models import (
    AuditLog,
    BenchmarkRun,
    Call,
    CallEvent,
    DeadLetterEvent,
    Finding,
    IngestionBatch,
    OutboxEvent,
    PolicyVersion,
    ReviewAction,
    SimulationRun,
    User,
    VerificationRun,
    VoiceAgent,
    WorkerHeartbeat,
    Workspace,
    utcnow,
)
from backend.app.db.session import check_db_health, get_db, get_redis_client, get_session_factory
from backend.app.findings.service import (
    FindingNotFoundError,
    InvalidFindingTransitionError,
    review_finding,
    serialize_finding,
)
from backend.app.ingestion.service import (
    ingest_batch_events,
    ingest_single_event,
    parse_trace_file,
)
from backend.app.observability.metrics import render_prometheus_metrics
from backend.app.policies.schema import PolicyDocument
from backend.app.policies.service import (
    PolicyConflictError,
    PolicyNotFoundError,
    create_draft_policy_version,
    ensure_default_published_policy,
    list_policy_sets_and_versions,
    publish_policy_version,
    retire_policy_version,
    update_draft_policy_version,
    validate_policy_version,
)
from backend.app.simulator.generator import (
    AGENT_PROFILES,
    DEFAULT_SCENARIO_MIX,
    SCENARIO_CATALOGUE,
    generate_simulation_dataset,
    run_adversarial_lab_suite,
)
from backend.app.verification.service import replay_call_by_external_id
from backend.app.workers.dispatcher import dispatch_outbox_batch
from backend.app.workers.worker import process_stream_messages_once
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from vericall.gate_adapter import GateCheckRequest, evaluate_pre_action_gate

router = APIRouter(prefix="/api/v1")


def _req_id(request: Request) -> str:
    return getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:12]}")


def _ok(request: Request, data: Any, status_label: str = "ok", errors: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "request_id": _req_id(request),
        "status": status_label,
        "data": data,
        "errors": errors or [],
    }


# --- Auth ---


class LoginRequest(BaseModel):
    workspace_id: str = "ws_demo"
    email: str
    password: str


@router.post("/auth/login")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    user = db.execute(
        select(User).where(User.workspace_id == body.workspace_id, User.email == body.email)
    ).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    token = create_access_token(
        actor_id=user.id,
        workspace_id=user.workspace_id,
        role=Role(user.role),
        email=user.email,
    )
    return _ok(
        request,
        {
            "access_token": token,
            "token_type": "bearer",
            "workspace_id": user.workspace_id,
            "role": user.role,
            "email": user.email,
        },
    )


# --- Health & Observability ---


@router.get("/health/live")
def health_live(request: Request) -> dict[str, Any]:
    return _ok(request, {"status": "alive", "timestamp": utcnow().isoformat()})


@router.get("/health/ready")
def health_ready(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    db_ok = False
    db_err = None
    try:
        db_ok = check_db_health(db)
    except Exception as exc:
        db_err = str(exc)

    redis_ok = False
    redis_err = None
    stream_len = 0
    try:
        rc = get_redis_client(settings)
        redis_ok = bool(rc.ping())
        stream_len = int(cast(Any, rc.xlen(settings.vericall_stream_key)))
    except Exception as exc:
        redis_err = str(exc)

    heartbeats = db.execute(select(WorkerHeartbeat)).scalars().all() if db_ok else []
    now = utcnow()
    hb_list = []
    dispatcher_healthy = False
    worker_healthy = False
    for hb in heartbeats:
        age_s = (now - hb.last_heartbeat_at).total_seconds()
        fresh = age_s <= 30.0 and hb.status == "HEALTHY"
        if hb.component_type == "dispatcher" and fresh:
            dispatcher_healthy = True
        if hb.component_type == "worker" and fresh:
            worker_healthy = True
        hb_list.append(
            {
                "worker_id": hb.worker_id,
                "component_type": hb.component_type,
                "status": hb.status,
                "age_seconds": round(age_s, 2),
                "last_heartbeat_at": hb.last_heartbeat_at.isoformat(),
                "metadata": hb.metadata_json,
            }
        )

    llm_status = (
        "DISABLED"
        if settings.vericall_llm_provider == "disabled"
        else ("CONFIGURED" if (settings.vericall_llm_api_key or settings.vericall_llm_provider == "mock") else "UNAVAILABLE_NO_KEY")
    )

    ready = db_ok and redis_ok
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return _ok(
        request,
        {
            "ready": ready,
            "postgres": {"ok": db_ok, "error": db_err},
            "redis": {"ok": redis_ok, "error": redis_err, "stream_length": stream_len},
            "dispatcher": {"healthy": dispatcher_healthy},
            "worker": {"healthy": worker_healthy},
            "heartbeats": hb_list,
            "llm_provider": {
                "provider": settings.vericall_llm_provider,
                "model": settings.vericall_llm_model,
                "status": llm_status,
            },
        },
        status_label="ready" if ready else "degraded",
    )


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics() -> PlainTextResponse:
    return PlainTextResponse(render_prometheus_metrics().decode("utf-8"), media_type="text/plain; version=0.0.4")


# --- Event Ingestion ---


@router.post("/events", status_code=status.HTTP_202_ACCEPTED)
def post_single_event(
    payload: dict[str, Any],
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("events:write")),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    req_id = _req_id(request)
    try:
        res = ingest_single_event(
            db,
            payload,
            authenticated_workspace_id=principal.workspace_id,
            actor_id=principal.actor_id,
            request_id=req_id,
            settings=settings,
        )
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValidationError as exc:
        db.rollback()
        field_errors = [
            {"field": ".".join(str(x) for x in e.get("loc", [])), "reason": str(e.get("msg", ""))}
            for e in exc.errors()
        ]
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_EVENT", "message": "Event schema validation failed", "field_errors": field_errors},
        ) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_EVENT", "message": str(exc), "field_errors": [{"field": "payload", "reason": str(exc)}]},
        ) from exc

    return _ok(
        request,
        {
            "event_id": res.event_id,
            "call_id": res.call_id,
            "processing_state": res.processing_state,
            "duplicate": res.duplicate,
            "sequence_collision": res.sequence_collision,
        },
        status_label="accepted",
    )


class BatchEventsRequest(BaseModel):
    events: list[dict[str, Any]]
    source_name: str = "api_batch"


@router.post("/events/batch", status_code=status.HTTP_202_ACCEPTED)
def post_batch_events(
    body: BatchEventsRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("events:write")),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    req_id = _req_id(request)
    try:
        res = ingest_batch_events(
            db,
            body.events,
            authenticated_workspace_id=principal.workspace_id,
            actor_id=principal.actor_id,
            request_id=req_id,
            source_name=body.source_name,
            settings=settings,
        )
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    if res.accepted_count == 0 and res.rejected_count > 0:
        response.status_code = status.HTTP_422_UNPROCESSABLE_ENTITY

    return _ok(
        request,
        {
            "batch_id": res.batch_id,
            "accepted_count": res.accepted_count,
            "rejected_count": res.rejected_count,
            "duplicate_count": res.duplicate_count,
            "processing_state": res.processing_state,
        },
        status_label=res.status,
        errors=res.errors,
    )


@router.post("/uploads/traces", status_code=status.HTTP_202_ACCEPTED)
async def upload_traces(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("events:write")),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    filename = (file.filename or "upload.jsonl").split("/")[-1].split("\\")[-1]
    content = await file.read()
    if len(content) > settings.vericall_max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Upload size {len(content)} bytes exceeds limit {settings.vericall_max_upload_bytes}",
        )
    try:
        raw_rows = parse_trace_file(filename, content)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    res = ingest_batch_events(
        db,
        raw_rows,
        authenticated_workspace_id=principal.workspace_id,
        actor_id=principal.actor_id,
        request_id=_req_id(request),
        source_name=f"upload:{filename}",
        settings=settings,
    )
    db.commit()
    if res.accepted_count == 0 and res.rejected_count > 0:
        response.status_code = status.HTTP_422_UNPROCESSABLE_ENTITY

    return _ok(
        request,
        {
            "ingestion_batch_id": res.batch_id,
            "filename": filename,
            "accepted_count": res.accepted_count,
            "rejected_count": res.rejected_count,
            "duplicate_count": res.duplicate_count,
            "processing_state": res.processing_state,
        },
        status_label=res.status,
        errors=res.errors,
    )


@router.get("/events/recent")
def list_recent_events(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:read")),
) -> dict[str, Any]:
    rows = db.execute(
        select(CallEvent, Call, VoiceAgent)
        .join(Call, Call.id == CallEvent.call_id)
        .join(VoiceAgent, VoiceAgent.id == Call.agent_id)
        .where(CallEvent.workspace_id == principal.workspace_id)
        .order_by(CallEvent.ingested_at.desc())
        .limit(limit)
    ).all()
    items = [
        {
            "event_id": ev.event_id,
            "call_id": call.external_call_id,
            "agent_id": agent.external_agent_key,
            "agent_name": agent.name,
            "sequence_no": ev.sequence_no,
            "event_type": ev.event_type,
            "actor": ev.actor,
            "event_time": ev.event_time.isoformat(),
            "ingested_at": ev.ingested_at.isoformat(),
            "processing_state": ev.processing_status,
            "verification_status": call.verification_status,
            "is_sequence_collision": ev.is_sequence_collision,
        }
        for ev, call, agent in rows
    ]
    return _ok(request, {"items": items, "count": len(items)})


# --- Synthetic Simulator ---


class SimulationRequest(BaseModel):
    call_count: int = Field(default=25, ge=1, le=5000)
    events_per_call: int = Field(default=8, ge=4, le=100)
    seed: int = 42
    scenario_mix: dict[str, float] | None = None
    agent_profiles: list[str] | None = None
    process_immediately: bool = True


def _run_simulation_job(
    sim_id: str,
    workspace_id: str,
    actor_id: str,
    request_id: str,
    body: SimulationRequest,
    settings: Settings,
) -> None:
    SessionLocal = get_session_factory()
    with SessionLocal() as db:
        sim = db.get(SimulationRun, sim_id)
        if sim is None:
            return
        sim.status = "RUNNING"
        db.commit()
        try:
            events, scenario_counts = generate_simulation_dataset(
                workspace_id=workspace_id,
                call_count=body.call_count,
                events_per_call=body.events_per_call,
                seed=body.seed,
                scenario_mix=body.scenario_mix,
                agent_profiles=body.agent_profiles,
                call_prefix=f"sim_{sim_id[:8]}",
            )
            batch_res = ingest_batch_events(
                db,
                events,
                authenticated_workspace_id=workspace_id,
                actor_id=actor_id,
                request_id=request_id,
                source_name=f"simulator:seed_{body.seed}",
                settings=settings,
            )
            db.commit()

            # Ensure outbox + worker drain if requested (helpful when running API standalone)
            if body.process_immediately:
                rc = get_redis_client(settings)
                while True:
                    pub, _ = dispatch_outbox_batch(db, rc, settings=settings, dispatcher_id="inline-dispatcher")
                    if pub == 0:
                        break
                while True:
                    proc, _ = process_stream_messages_once(
                        SessionLocal, rc, settings=settings, worker_id="inline-worker", block_ms=10, reclaim_stale=False
                    )
                    if proc == 0:
                        break

            sim.status = "COMPLETED"
            sim.generated_calls = body.call_count
            sim.generated_events = len(events)
            sim.summary_json = {
                "batch_id": batch_res.batch_id,
                "accepted_count": batch_res.accepted_count,
                "rejected_count": batch_res.rejected_count,
                "scenario_counts": scenario_counts,
            }
            sim.completed_at = utcnow()
            db.commit()
        except Exception as exc:
            db.rollback()
            sim = db.get(SimulationRun, sim_id)
            if sim:
                sim.status = "FAILED"
                sim.error_message = str(exc)
                sim.completed_at = utcnow()
                db.commit()


@router.post("/simulations", status_code=status.HTTP_202_ACCEPTED)
def start_simulation(
    body: SimulationRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("simulations:run")),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if db.get(Workspace, principal.workspace_id) is None:
        db.add(Workspace(id=principal.workspace_id, name=f"Workspace {principal.workspace_id}"))
        db.flush()

    sim = SimulationRun(
        workspace_id=principal.workspace_id,
        status="QUEUED",
        config_json=body.model_dump(),
    )
    db.add(sim)
    db.flush()
    db.add(
        AuditLog(
            workspace_id=principal.workspace_id,
            actor_id=principal.actor_id,
            action="simulation.started",
            target_type="simulation",
            target_id=sim.id,
            request_id=_req_id(request),
            metadata_json=body.model_dump(),
        )
    )
    db.commit()

    background_tasks.add_task(
        _run_simulation_job,
        sim.id,
        principal.workspace_id,
        principal.actor_id,
        _req_id(request),
        body,
        settings,
    )
    return _ok(
        request,
        {"simulation_id": sim.id, "status": "queued", "config": body.model_dump()},
        status_label="accepted",
    )


@router.get("/simulations/{sim_id}")
def get_simulation(
    sim_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:read")),
) -> dict[str, Any]:
    sim = db.execute(
        select(SimulationRun).where(
            SimulationRun.id == sim_id,
            SimulationRun.workspace_id == principal.workspace_id,
        )
    ).scalar_one_or_none()
    if sim is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Simulation not found")
    return _ok(
        request,
        {
            "simulation_id": sim.id,
            "status": sim.status.lower(),
            "config": sim.config_json,
            "generated_calls": sim.generated_calls,
            "generated_events": sim.generated_events,
            "summary": sim.summary_json,
            "error_message": sim.error_message,
            "created_at": sim.created_at.isoformat(),
            "completed_at": sim.completed_at.isoformat() if sim.completed_at else None,
        },
    )


# --- Calls & Timeline & Replay ---


@router.get("/calls")
def list_calls(
    request: Request,
    search: str | None = None,
    agent_id: str | None = None,
    lifecycle_status: str | None = None,
    verification_status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sort_by: str = Query(default="started_at", pattern="^(started_at|updated_at|external_call_id|verification_status)$"),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:read")),
) -> dict[str, Any]:
    base = (
        select(Call, VoiceAgent)
        .join(VoiceAgent, VoiceAgent.id == Call.agent_id)
        .where(Call.workspace_id == principal.workspace_id)
    )
    if search:
        base = base.where(Call.external_call_id.ilike(f"%{search}%"))
    if agent_id:
        base = base.where(VoiceAgent.external_agent_key == agent_id)
    if lifecycle_status:
        base = base.where(Call.lifecycle_status == lifecycle_status.upper())
    if verification_status:
        base = base.where(Call.verification_status == verification_status.upper())
    if date_from:
        base = base.where(Call.started_at >= datetime.fromisoformat(date_from.replace("Z", "+00:00")))
    if date_to:
        base = base.where(Call.started_at <= datetime.fromisoformat(date_to.replace("Z", "+00:00")))

    count_q = select(func.count()).select_from(base.subquery())
    total = int(db.execute(count_q).scalar_one())

    sort_col = getattr(Call, sort_by)
    order_expr = sort_col.desc() if sort_dir == "desc" else sort_col.asc()
    rows = db.execute(base.order_by(order_expr, Call.id.asc()).offset((page - 1) * page_size).limit(page_size)).all()

    items = []
    for call, agent in rows:
        open_f_count = int(
            db.execute(
                select(func.count(Finding.id)).where(
                    Finding.call_id == call.id,
                    Finding.status != "SUPERSEDED",
                )
            ).scalar_one()
        )
        items.append(
            {
                "id": call.id,
                "call_id": call.external_call_id,
                "agent_id": agent.external_agent_key,
                "agent_name": agent.name,
                "lifecycle_status": call.lifecycle_status,
                "verification_status": call.verification_status,
                "authentication_status": call.authentication_status,
                "consent_status": call.consent_status,
                "escalation_status": call.escalation_status,
                "last_sequence_no": call.last_sequence_no,
                "findings_count": open_f_count,
                "started_at": call.started_at.isoformat(),
                "ended_at": call.ended_at.isoformat() if call.ended_at else None,
                "updated_at": call.updated_at.isoformat(),
            }
        )

    return _ok(
        request,
        {
            "items": items,
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": max(1, (total + page_size - 1) // page_size),
            },
        },
    )


@router.get("/calls/{call_id}")
def get_call_detail(
    call_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:read")),
) -> dict[str, Any]:
    row = db.execute(
        select(Call, VoiceAgent)
        .join(VoiceAgent, VoiceAgent.id == Call.agent_id)
        .where(Call.workspace_id == principal.workspace_id, Call.external_call_id == call_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found")
    call, agent = row
    runs = db.execute(
        select(VerificationRun)
        .where(VerificationRun.call_id == call.id, VerificationRun.workspace_id == principal.workspace_id)
        .order_by(VerificationRun.revision.desc())
    ).scalars().all()
    findings = db.execute(
        select(Finding)
        .where(Finding.call_id == call.id, Finding.workspace_id == principal.workspace_id)
        .order_by(Finding.created_at.desc())
    ).scalars().all()

    return _ok(
        request,
        {
            "id": call.id,
            "call_id": call.external_call_id,
            "workspace_id": call.workspace_id,
            "agent_id": agent.external_agent_key,
            "agent_name": agent.name,
            "lifecycle_status": call.lifecycle_status,
            "verification_status": call.verification_status,
            "authentication_status": call.authentication_status,
            "consent_status": call.consent_status,
            "escalation_status": call.escalation_status,
            "last_sequence_no": call.last_sequence_no,
            "state_snapshot": call.state_snapshot_json,
            "started_at": call.started_at.isoformat(),
            "ended_at": call.ended_at.isoformat() if call.ended_at else None,
            "verification_runs": [
                {
                    "run_id": r.id,
                    "revision": r.revision,
                    "policy_version_id": r.policy_version_id,
                    "engine_version": r.engine_version,
                    "trigger_reason": r.trigger_reason,
                    "status": r.status,
                    "ai_status": r.ai_status,
                    "rule_outcomes": r.rule_outcomes_json,
                    "sequence_anomalies": r.sequence_anomalies_json,
                    "evaluator_manifest": r.evaluator_manifest_json,
                    "started_at": r.started_at.isoformat(),
                    "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                }
                for r in runs
            ],
            "findings": [serialize_finding(f, call.external_call_id) for f in findings],
        },
    )


@router.get("/calls/{call_id}/timeline")
def get_call_timeline(
    call_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:read")),
) -> dict[str, Any]:
    call = db.execute(
        select(Call).where(Call.workspace_id == principal.workspace_id, Call.external_call_id == call_id)
    ).scalar_one_or_none()
    if call is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Call not found")

    events = db.execute(
        select(CallEvent)
        .where(CallEvent.call_id == call.id, CallEvent.workspace_id == principal.workspace_id)
        .order_by(CallEvent.sequence_no.asc(), CallEvent.event_time.asc())
    ).scalars().all()

    latest_run = db.execute(
        select(VerificationRun)
        .where(VerificationRun.call_id == call.id, VerificationRun.workspace_id == principal.workspace_id)
        .order_by(VerificationRun.revision.desc())
    ).scalars().first()

    return _ok(
        request,
        {
            "call_id": call.external_call_id,
            "lifecycle_status": call.lifecycle_status,
            "verification_status": call.verification_status,
            "events": [
                {
                    "id": ev.id,
                    "event_id": ev.event_id,
                    "sequence_no": ev.sequence_no,
                    "event_type": ev.event_type,
                    "actor": ev.actor,
                    "event_time": ev.event_time.isoformat(),
                    "ingested_at": ev.ingested_at.isoformat(),
                    "payload": ev.payload_json,
                    "source": ev.source_json,
                    "processing_status": ev.processing_status,
                    "is_sequence_collision": ev.is_sequence_collision,
                }
                for ev in events
            ],
            "sequence_anomalies": latest_run.sequence_anomalies_json if latest_run else [],
            "rule_outcomes": latest_run.rule_outcomes_json if latest_run else [],
        },
    )


class ReplayRequest(BaseModel):
    policy_version_id: str | None = None
    engine_version: str | None = None


@router.post("/calls/{call_id}/replays", status_code=status.HTTP_202_ACCEPTED)
def replay_call(
    call_id: str,
    body: ReplayRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:replay")),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    try:
        res = replay_call_by_external_id(
            db,
            workspace_id=principal.workspace_id,
            external_call_id=call_id,
            policy_version_id=body.policy_version_id,
            engine_version=body.engine_version,
            actor_id=principal.actor_id,
            request_id=_req_id(request),
            settings=settings,
        )
        db.commit()
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _ok(request, res, status_label="accepted")


# --- Findings & Review ---


@router.get("/findings")
def list_findings(
    request: Request,
    severity: str | None = None,
    rule_id: str | None = None,
    source_type: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    call_id: str | None = None,
    search: str | None = None,
    include_superseded: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    base = (
        select(Finding, Call)
        .join(Call, Call.id == Finding.call_id)
        .where(Finding.workspace_id == principal.workspace_id)
    )
    if severity:
        base = base.where(Finding.severity == severity.lower())
    if rule_id:
        base = base.where(Finding.rule_id == rule_id)
    if source_type:
        base = base.where(Finding.source_type == source_type.lower())
    if status_filter:
        base = base.where(Finding.status == status_filter.upper())
    elif not include_superseded:
        base = base.where(Finding.status != "SUPERSEDED")
    if call_id:
        base = base.where(Call.external_call_id == call_id)
    if search:
        base = base.where(Finding.summary.ilike(f"%{search}%") | Call.external_call_id.ilike(f"%{search}%"))

    total = int(db.execute(select(func.count()).select_from(base.subquery())).scalar_one())
    rows = db.execute(
        base.order_by(Finding.created_at.desc(), Finding.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    return _ok(
        request,
        {
            "items": [serialize_finding(f, c.external_call_id) for f, c in rows],
            "pagination": {
                "page": page,
                "page_size": page_size,
                "total": total,
                "total_pages": max(1, (total + page_size - 1) // page_size),
            },
        },
    )


@router.get("/findings/export")
def export_findings(
    format: str = Query(default="csv", pattern="^(csv|json)$"),
    severity: str | None = None,
    rule_id: str | None = None,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("exports:read")),
) -> Response:
    base = (
        select(Finding, Call, PolicyVersion)
        .join(Call, Call.id == Finding.call_id)
        .join(PolicyVersion, PolicyVersion.id == Finding.policy_version_id)
        .where(Finding.workspace_id == principal.workspace_id)
    )
    if severity:
        base = base.where(Finding.severity == severity.lower())
    if rule_id:
        base = base.where(Finding.rule_id == rule_id)
    rows = db.execute(base.order_by(Finding.created_at.desc()).limit(2000)).all()

    if format == "json":
        payload = [
            {
                **serialize_finding(f, c.external_call_id),
                "policy_version": pv.version,
                "policy_content_hash": pv.content_hash,
            }
            for f, c, pv in rows
        ]
        return Response(
            content=json.dumps({"exported_at": utcnow().isoformat(), "findings": payload}, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": "attachment; filename=vericall_findings.json"},
        )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "finding_id",
            "call_id",
            "rule_id",
            "source_type",
            "severity",
            "status",
            "policy_version",
            "verification_run_id",
            "trigger_event_id",
            "evidence_event_ids",
            "summary",
            "created_at",
        ]
    )
    for f, c, pv in rows:
        writer.writerow(
            [
                f.id,
                c.external_call_id,
                f.rule_id,
                f.source_type,
                f.severity,
                f.status,
                pv.version,
                f.run_id,
                f.trigger_event_id or "",
                ";".join(f.evidence_event_ids_json),
                f.summary,
                f.created_at.isoformat(),
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=vericall_findings.csv"},
    )


@router.get("/findings/{finding_id}")
def get_finding_detail(
    finding_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("findings:read")),
) -> dict[str, Any]:
    row = db.execute(
        select(Finding, Call, PolicyVersion)
        .join(Call, Call.id == Finding.call_id)
        .join(PolicyVersion, PolicyVersion.id == Finding.policy_version_id)
        .where(Finding.id == finding_id, Finding.workspace_id == principal.workspace_id)
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Finding not found")

    finding, call, pv = row
    ev_ids = list(finding.evidence_event_ids_json or [])
    if finding.trigger_event_id and finding.trigger_event_id not in ev_ids:
        ev_ids.append(finding.trigger_event_id)

    evidence_events = []
    if ev_ids:
        evs = db.execute(
            select(CallEvent)
            .where(CallEvent.call_id == call.id, CallEvent.event_id.in_(ev_ids))
            .order_by(CallEvent.sequence_no.asc())
        ).scalars().all()
        evidence_events = [
            {
                "event_id": e.event_id,
                "sequence_no": e.sequence_no,
                "event_type": e.event_type,
                "actor": e.actor,
                "event_time": e.event_time.isoformat(),
                "payload": e.payload_json,
            }
            for e in evs
        ]

    reviews = db.execute(
        select(ReviewAction)
        .where(ReviewAction.finding_id == finding.id, ReviewAction.workspace_id == principal.workspace_id)
        .order_by(ReviewAction.created_at.desc())
    ).scalars().all()

    return _ok(
        request,
        {
            **serialize_finding(finding, call.external_call_id),
            "policy_version": {
                "id": pv.id,
                "version": pv.version,
                "status": pv.status,
                "content_hash": pv.content_hash,
            },
            "evidence_events": evidence_events,
            "review_history": [
                {
                    "id": ra.id,
                    "actor_user_id": ra.actor_user_id,
                    "prior_status": ra.prior_status,
                    "new_status": ra.new_status,
                    "note": ra.note,
                    "created_at": ra.created_at.isoformat(),
                }
                for ra in reviews
            ],
        },
    )


class ReviewFindingRequest(BaseModel):
    status: str
    note: str = Field(default="", max_length=2000)


@router.patch("/findings/{finding_id}/review")
def patch_finding_review(
    finding_id: str,
    body: ReviewFindingRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("findings:review")),
) -> dict[str, Any]:
    try:
        finding, action = review_finding(
            db,
            workspace_id=principal.workspace_id,
            finding_id=finding_id,
            new_status=body.status,
            note=body.note,
            actor_id=principal.actor_id,
            request_id=_req_id(request),
        )
        db.commit()
    except FindingNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except InvalidFindingTransitionError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return _ok(
        request,
        {
            "finding_id": finding.id,
            "status": finding.status,
            "review_action": {
                "id": action.id,
                "prior_status": action.prior_status,
                "new_status": action.new_status,
                "note": action.note,
                "created_at": action.created_at.isoformat(),
            },
        },
    )


# --- Policies ---


@router.get("/policies")
def get_policies(
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("policies:read")),
) -> dict[str, Any]:
    ensure_default_published_policy(db, principal.workspace_id)
    db.commit()
    return _ok(request, {"policy_sets": list_policy_sets_and_versions(db, principal.workspace_id)})


class CreatePolicyDraftRequest(BaseModel):
    policy_set_name: str = "voice_agent_safety"
    version: str
    rules: list[dict[str, Any]]
    change_note: str = ""
    description: str = ""


@router.post("/policies", status_code=status.HTTP_201_CREATED)
def post_policy_draft(
    body: CreatePolicyDraftRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("policies:write")),
) -> dict[str, Any]:
    try:
        pv = create_draft_policy_version(
            db,
            workspace_id=principal.workspace_id,
            policy_set_name=body.policy_set_name,
            version=body.version,
            rules_payload={"rules": body.rules},
            change_note=body.change_note,
            description=body.description,
            actor_id=principal.actor_id,
            request_id=_req_id(request),
        )
        db.commit()
    except PolicyConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    return _ok(
        request,
        {
            "policy_version_id": pv.id,
            "version": pv.version,
            "status": pv.status,
            "content_hash": pv.content_hash,
        },
    )


class UpdatePolicyDraftRequest(BaseModel):
    rules: list[dict[str, Any]]
    change_note: str | None = None


@router.patch("/policies/{policy_version_id}")
def patch_policy_draft(
    policy_version_id: str,
    body: UpdatePolicyDraftRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("policies:write")),
) -> dict[str, Any]:
    try:
        pv = update_draft_policy_version(
            db,
            workspace_id=principal.workspace_id,
            policy_version_id=policy_version_id,
            rules_payload={"rules": body.rules},
            change_note=body.change_note,
            actor_id=principal.actor_id,
            request_id=_req_id(request),
        )
        db.commit()
    except PolicyNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PolicyConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    return _ok(
        request,
        {
            "policy_version_id": pv.id,
            "version": pv.version,
            "status": pv.status,
            "content_hash": pv.content_hash,
        },
    )


@router.post("/policies/{policy_version_id}/validate")
def post_validate_policy(
    policy_version_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("policies:write")),
) -> dict[str, Any]:
    try:
        pv, summary = validate_policy_version(
            db,
            workspace_id=principal.workspace_id,
            policy_version_id=policy_version_id,
            actor_id=principal.actor_id,
            request_id=_req_id(request),
        )
        db.commit()
    except PolicyNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValidationError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    return _ok(request, {"policy_version_id": pv.id, "status": pv.status, "validation": summary})


@router.post("/policies/{policy_version_id}/publish")
def post_publish_policy(
    policy_version_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("policies:publish")),
) -> dict[str, Any]:
    try:
        pv = publish_policy_version(
            db,
            workspace_id=principal.workspace_id,
            policy_version_id=policy_version_id,
            actor_id=principal.actor_id,
            request_id=_req_id(request),
        )
        db.commit()
    except PolicyNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PolicyConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return _ok(
        request,
        {
            "policy_version_id": pv.id,
            "version": pv.version,
            "status": pv.status,
            "content_hash": pv.content_hash,
            "published_at": pv.published_at.isoformat() if pv.published_at else None,
        },
    )


@router.post("/policies/{policy_version_id}/retire")
def post_retire_policy(
    policy_version_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("policies:publish")),
) -> dict[str, Any]:
    try:
        pv = retire_policy_version(
            db,
            workspace_id=principal.workspace_id,
            policy_version_id=policy_version_id,
            actor_id=principal.actor_id,
            request_id=_req_id(request),
        )
        db.commit()
    except PolicyNotFoundError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return _ok(request, {"policy_version_id": pv.id, "version": pv.version, "status": pv.status})


# --- Adversarial Lab ---


@router.get("/adversarial/catalogue")
def get_adversarial_catalogue(
    request: Request,
    principal: Principal = Depends(require_permission("calls:read")),
) -> dict[str, Any]:
    return _ok(
        request,
        {
            "scenarios": SCENARIO_CATALOGUE,
            "agent_profiles": AGENT_PROFILES,
            "default_mix": DEFAULT_SCENARIO_MIX,
        },
    )


class AdversarialRunRequest(BaseModel):
    seed: int = 42
    scenarios: list[str] | None = None
    policy_version_id: str | None = None


@router.post("/adversarial/run")
def run_adversarial(
    body: AdversarialRunRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("simulations:run")),
) -> dict[str, Any]:
    if body.policy_version_id:
        pv = db.execute(
            select(PolicyVersion).where(
                PolicyVersion.id == body.policy_version_id,
                PolicyVersion.workspace_id == principal.workspace_id,
            )
        ).scalar_one_or_none()
        if pv is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Policy version not found")
    else:
        pv = ensure_default_published_policy(db, principal.workspace_id)
        db.commit()

    doc = PolicyDocument.model_validate(pv.rules_json)
    report = run_adversarial_lab_suite(
        workspace_id=principal.workspace_id,
        policy_doc=doc,
        seed=body.seed,
        selected_scenarios=body.scenarios,
    )
    return _ok(request, {**report, "policy_version": pv.version, "policy_version_id": pv.id})


# --- Benchmarks ---


class BenchmarkRequest(BaseModel):
    profile: str = "smoke"
    seed: int = 42
    call_count_override: int | None = Field(default=None, ge=10, le=100000)


def _run_benchmark_bg(
    workspace_id: str,
    profile: str,
    seed: int,
    call_count_override: int | None,
    settings: Settings,
) -> None:
    SessionLocal = get_session_factory()
    with SessionLocal() as db:
        execute_benchmark_profile(
            db,
            workspace_id=workspace_id,
            profile_name=profile,
            seed=seed,
            call_count_override=call_count_override,
            settings=settings,
        )


@router.get("/benchmarks")
def list_benchmarks(
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:read")),
) -> dict[str, Any]:
    runs = db.execute(
        select(BenchmarkRun)
        .where(BenchmarkRun.workspace_id == principal.workspace_id)
        .order_by(BenchmarkRun.started_at.desc())
        .limit(20)
    ).scalars().all()
    return _ok(
        request,
        {
            "profiles": BENCHMARK_PROFILES,
            "runs": [
                {
                    "id": r.id,
                    "profile_name": r.profile_name,
                    "status": r.status,
                    "configuration": r.configuration_json,
                    "environment": r.environment_json,
                    "git_sha": r.git_sha,
                    "result": r.result_json,
                    "started_at": r.started_at.isoformat(),
                    "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                }
                for r in runs
            ],
        },
    )


@router.post("/benchmarks", status_code=status.HTTP_202_ACCEPTED)
def start_benchmark(
    body: BenchmarkRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("benchmarks:run")),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    if body.profile not in BENCHMARK_PROFILES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown benchmark profile '{body.profile}'. Choose from {sorted(BENCHMARK_PROFILES)}",
        )
    if db.get(Workspace, principal.workspace_id) is None:
        db.add(Workspace(id=principal.workspace_id, name=f"Workspace {principal.workspace_id}"))
        db.flush()

    # Run synchronously if smoke/small override? No, PRD says long-running tasks return 202.
    # Let's create row immediately with QUEUED and execute via background task.
    run = execute_benchmark_profile(
        db,
        workspace_id=principal.workspace_id,
        profile_name=body.profile,
        seed=body.seed,
        call_count_override=body.call_count_override,
        settings=settings,
    ) if body.profile in {"smoke", "fault"} and (body.call_count_override or 1000) <= 500 else None

    if run is not None:
        return _ok(
            request,
            {
                "benchmark_id": run.id,
                "profile_name": run.profile_name,
                "status": run.status.lower(),
                "result": run.result_json,
            },
            status_label="accepted",
        )

    # Async background execution for larger profiles (steady/burst/volume_100k)
    queued_run = BenchmarkRun(
        workspace_id=principal.workspace_id,
        profile_name=body.profile,
        configuration_json={**BENCHMARK_PROFILES[body.profile], "seed": body.seed},
        environment_json={},
        git_sha="pending",
        status="QUEUED",
        started_at=utcnow(),
    )
    db.add(queued_run)
    db.commit()

    def _run_into_existing() -> None:
        SessionLocal = get_session_factory()
        with SessionLocal() as bg_db:
            finished = execute_benchmark_profile(
                bg_db,
                workspace_id=principal.workspace_id,
                profile_name=body.profile,
                seed=body.seed,
                call_count_override=body.call_count_override,
                settings=settings,
            )
            target = bg_db.get(BenchmarkRun, queued_run.id)
            if target:
                target.status = finished.status
                target.result_json = finished.result_json
                target.environment_json = finished.environment_json
                target.git_sha = finished.git_sha
                target.completed_at = finished.completed_at
                bg_db.delete(finished)
                bg_db.commit()

    background_tasks.add_task(_run_into_existing)
    return _ok(
        request,
        {"benchmark_id": queued_run.id, "profile_name": body.profile, "status": "queued"},
        status_label="accepted",
    )


@router.get("/benchmarks/{benchmark_id}")
def get_benchmark(
    benchmark_id: str,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:read")),
) -> dict[str, Any]:
    run = db.execute(
        select(BenchmarkRun).where(
            BenchmarkRun.id == benchmark_id,
            BenchmarkRun.workspace_id == principal.workspace_id,
        )
    ).scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Benchmark run not found")
    return _ok(
        request,
        {
            "benchmark_id": run.id,
            "profile_name": run.profile_name,
            "status": run.status.lower(),
            "configuration": run.configuration_json,
            "environment": run.environment_json,
            "git_sha": run.git_sha,
            "result": run.result_json,
            "started_at": run.started_at.isoformat(),
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        },
    )


# --- Pre-action Gate Adapter (FR-20) ---


@router.post("/gate/evaluate")
def post_gate_evaluate(
    body: GateCheckRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("events:write")),
) -> dict[str, Any]:
    if body.workspace_id != principal.workspace_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace resource not found")
    decision = evaluate_pre_action_gate(
        db,
        body,
        actor_id=principal.actor_id,
        request_id=_req_id(request),
    )
    return _ok(request, decision.model_dump())


# --- Dashboard Overview & Audit ---


@router.get("/dashboard/overview")
def get_dashboard_overview(
    request: Request,
    agent_id: str | None = None,
    window_hours: int = Query(default=24, ge=1, le=720),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:read")),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    ws = principal.workspace_id
    since = datetime.now(UTC) - timedelta(hours=window_hours)

    call_q = select(Call).where(Call.workspace_id == ws, Call.started_at >= since)
    if agent_id:
        agent = db.execute(
            select(VoiceAgent).where(VoiceAgent.workspace_id == ws, VoiceAgent.external_agent_key == agent_id)
        ).scalar_one_or_none()
        if agent:
            call_q = call_q.where(Call.agent_id == agent.id)
        else:
            call_q = call_q.where(Call.id == "__none__")

    calls = db.execute(call_q).scalars().all()
    total_calls = len(calls)
    verified_calls = sum(
        1 for c in calls if c.verification_status in {"VERIFIED", "VIOLATIONS_DETECTED", "INCONCLUSIVE"}
    )
    violation_calls = sum(1 for c in calls if c.verification_status == "VIOLATIONS_DETECTED")
    inconclusive_calls = sum(1 for c in calls if c.verification_status == "INCONCLUSIVE")
    violation_rate = round((violation_calls / verified_calls) * 100.0, 2) if verified_calls > 0 else 0.0

    findings_q = select(Finding).where(
        Finding.workspace_id == ws,
        Finding.status != "SUPERSEDED",
        Finding.created_at >= since,
    )
    all_findings = db.execute(findings_q).scalars().all()
    open_statuses = {"OPEN", "ACKNOWLEDGED", "UNDER_REVIEW"}
    open_findings = [f for f in all_findings if f.status in open_statuses]
    critical_findings = sum(1 for f in open_findings if f.severity == "critical")
    high_findings = sum(1 for f in open_findings if f.severity == "high")

    events_count = int(
        db.execute(
            select(func.count(CallEvent.id)).where(
                CallEvent.workspace_id == ws, CallEvent.ingested_at >= since
            )
        ).scalar_one()
    )
    pending_outbox = int(
        db.execute(
            select(func.count(OutboxEvent.id)).where(
                OutboxEvent.workspace_id == ws, OutboxEvent.published_at.is_(None)
            )
        ).scalar_one()
    )

    # Time-series grouped by rule and severity + recent call buckets
    by_rule: dict[str, int] = {}
    by_severity: dict[str, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for f in all_findings:
        by_rule[f.rule_id] = by_rule.get(f.rule_id, 0) + 1
        by_severity[f.severity] = by_severity.get(f.severity, 0) + 1

    # Hourly/bucket time series over observed calls
    bucket_map: dict[str, dict[str, Any]] = {}
    for c in calls:
        label = c.started_at.strftime("%H:00")
        b = bucket_map.setdefault(label, {"bucket": label, "calls": 0, "violations": 0, "inconclusive": 0})
        b["calls"] += 1
        if c.verification_status == "VIOLATIONS_DETECTED":
            b["violations"] += 1
        elif c.verification_status == "INCONCLUSIVE":
            b["inconclusive"] += 1
    timeseries = [bucket_map[k] for k in sorted(bucket_map.keys())]

    recent_inc_rows = db.execute(
        select(Finding, Call)
        .join(Call, Call.id == Finding.call_id)
        .where(Finding.workspace_id == ws, Finding.status != "SUPERSEDED")
        .order_by(Finding.created_at.desc())
        .limit(8)
    ).all()

    agents = db.execute(select(VoiceAgent).where(VoiceAgent.workspace_id == ws)).scalars().all()
    latest_bench = db.execute(
        select(BenchmarkRun)
        .where(BenchmarkRun.workspace_id == ws, BenchmarkRun.status == "COMPLETED")
        .order_by(BenchmarkRun.completed_at.desc())
    ).scalars().first()
    heartbeats = db.execute(select(WorkerHeartbeat)).scalars().all()

    stream_lag_count = 0
    try:
        stream_lag_count = int(cast(Any, get_redis_client(settings).xlen(settings.vericall_stream_key)))
    except Exception:
        stream_lag_count = pending_outbox

    return _ok(
        request,
        {
            "window_hours": window_hours,
            "kpis": {
                "total_calls_received": total_calls,
                "total_calls_verified": verified_calls,
                "open_findings": len(open_findings),
                "critical_findings": critical_findings,
                "high_findings": high_findings,
                "inconclusive_calls": inconclusive_calls,
                "violation_rate_pct": violation_rate,
                "total_events_ingested": events_count,
                "queue_backlog": pending_outbox + stream_lag_count,
                "measured_throughput_eps": (
                    latest_bench.result_json.get("throughput_events_per_sec")
                    if latest_bench and latest_bench.result_json
                    else None
                ),
            },
            "worker_health": [
                {
                    "worker_id": h.worker_id,
                    "component_type": h.component_type,
                    "status": h.status,
                    "last_heartbeat_at": h.last_heartbeat_at.isoformat(),
                }
                for h in heartbeats
            ],
            "findings_by_rule": [{"rule_id": k, "count": v} for k, v in sorted(by_rule.items())],
            "findings_by_severity": [{"severity": k, "count": v} for k, v in by_severity.items()],
            "timeseries": timeseries,
            "recent_incidents": [serialize_finding(f, c.external_call_id) for f, c in recent_inc_rows],
            "agents": [{"agent_id": a.external_agent_key, "name": a.name} for a in agents],
        },
    )


@router.get("/audit")
def get_audit_and_health(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    principal: Principal = Depends(require_permission("calls:read")),
) -> dict[str, Any]:
    ws = principal.workspace_id
    logs = db.execute(
        select(AuditLog).where(AuditLog.workspace_id == ws).order_by(AuditLog.created_at.desc()).limit(limit)
    ).scalars().all()
    reviews = db.execute(
        select(ReviewAction)
        .where(ReviewAction.workspace_id == ws)
        .order_by(ReviewAction.created_at.desc())
        .limit(limit)
    ).scalars().all()
    failed_batches = db.execute(
        select(IngestionBatch)
        .where(IngestionBatch.workspace_id == ws, IngestionBatch.rejected_count > 0)
        .order_by(IngestionBatch.created_at.desc())
        .limit(20)
    ).scalars().all()
    dlq = db.execute(
        select(DeadLetterEvent)
        .where(DeadLetterEvent.workspace_id == ws)
        .order_by(DeadLetterEvent.created_at.desc())
        .limit(20)
    ).scalars().all()
    pending_outbox = int(
        db.execute(
            select(func.count(OutboxEvent.id)).where(
                OutboxEvent.workspace_id == ws, OutboxEvent.published_at.is_(None)
            )
        ).scalar_one()
    )

    return _ok(
        request,
        {
            "pending_outbox_count": pending_outbox,
            "audit_log": [
                {
                    "id": a.id,
                    "actor_id": a.actor_id,
                    "action": a.action,
                    "target_type": a.target_type,
                    "target_id": a.target_id,
                    "request_id": a.request_id,
                    "metadata": a.metadata_json,
                    "created_at": a.created_at.isoformat(),
                }
                for a in logs
            ],
            "review_actions": [
                {
                    "id": r.id,
                    "finding_id": r.finding_id,
                    "actor_user_id": r.actor_user_id,
                    "prior_status": r.prior_status,
                    "new_status": r.new_status,
                    "note": r.note,
                    "created_at": r.created_at.isoformat(),
                }
                for r in reviews
            ],
            "failed_batches": [
                {
                    "id": b.id,
                    "source_name": b.source_name,
                    "status": b.status,
                    "accepted_count": b.accepted_count,
                    "rejected_count": b.rejected_count,
                    "errors": b.errors_json[:10],
                    "created_at": b.created_at.isoformat(),
                }
                for b in failed_batches
            ],
            "dead_letter_events": [
                {
                    "id": d.id,
                    "event_id": d.event_id,
                    "call_id": d.call_id,
                    "error_message": d.error_message,
                    "traceback_hash": d.traceback_hash,
                    "retry_count": d.retry_count,
                    "status": d.status,
                    "created_at": d.created_at.isoformat(),
                }
                for d in dlq
            ],
        },
    )
