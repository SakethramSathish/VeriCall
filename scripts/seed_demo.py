"""Seed (or reset) synthetic demonstration workspace, users, policies, and initial traces."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend.app.core.config import get_settings  # noqa: E402
from backend.app.core.security import hash_password
from backend.app.db.models import (
    AuditLog,
    BenchmarkRun,
    Call,
    CallEvent,
    DeadLetterEvent,
    Finding,
    GateDecision,
    IngestionBatch,
    OutboxEvent,
    ReviewAction,
    SimulationRun,
    User,
    VerificationRun,
    Workspace,
)
from backend.app.db.session import get_redis_client, get_session_factory
from backend.app.ingestion.service import ingest_batch_events
from backend.app.policies.service import ensure_default_published_policy
from backend.app.simulator.generator import SCENARIO_CATALOGUE, generate_simulation_dataset
from backend.app.workers.dispatcher import dispatch_outbox_batch
from backend.app.workers.worker import process_stream_messages_once
from sqlalchemy import delete, select


def reset_workspace_data(workspace_id: str) -> None:
    SessionLocal = get_session_factory()
    with SessionLocal() as db:
        for model in (
            ReviewAction,
            Finding,
            VerificationRun,
            CallEvent,
            Call,
            OutboxEvent,
            IngestionBatch,
            DeadLetterEvent,
            GateDecision,
            SimulationRun,
            BenchmarkRun,
            AuditLog,
        ):
            db.execute(delete(model).where(model.workspace_id == workspace_id))
        db.commit()


def seed_demo(reset: bool = False) -> dict[str, int]:
    cfg = get_settings()
    ws_id = cfg.vericall_default_workspace_id
    if reset:
        reset_workspace_data(ws_id)

    SessionLocal = get_session_factory()
    with SessionLocal() as db:
        if db.get(Workspace, ws_id) is None:
            db.add(Workspace(id=ws_id, name="VeriCall Demo Workspace"))
            db.flush()

        # Seed demo RBAC users (synthetic credentials for local testing only)
        demo_users = [
            ("admin@vericall.local", "administrator"),
            ("operator@vericall.local", "operator"),
            ("reviewer@vericall.local", "reviewer"),
            ("auditor@vericall.local", "read_only"),
        ]
        for email, role in demo_users:
            existing = db.execute(
                select(User).where(User.workspace_id == ws_id, User.email == email)
            ).scalar_one_or_none()
            if existing is None:
                db.add(
                    User(
                        workspace_id=ws_id,
                        email=email,
                        role=role,
                        password_hash=hash_password("vericall-demo-only"),
                        status="active",
                    )
                )

        ensure_default_published_policy(db, ws_id)
        db.commit()

        # Seed 36 representative calls covering all scenarios
        mix = {s["scenario_id"]: 1.0 for s in SCENARIO_CATALOGUE if s["scenario_id"] != "semantic_pressure"}
        events, _ = generate_simulation_dataset(
            workspace_id=ws_id,
            call_count=36,
            events_per_call=8,
            seed=2026,
            scenario_mix=mix,
            call_prefix="demo",
        )
        # Ensure every call has deterministic example IDs and ingest
        batch_res = ingest_batch_events(
            db,
            events,
            authenticated_workspace_id=ws_id,
            actor_id="seed_script",
            request_id="req_seed_demo",
            source_name="seed_demo_pack",
            settings=cfg,
        )
        db.commit()

        # Dispatch & verify via worker pipeline
        rc = get_redis_client(cfg)
        while True:
            pub, _ = dispatch_outbox_batch(db, rc, settings=cfg, dispatcher_id="seed-dispatcher")
            if pub == 0:
                break
        while True:
            proc, _ = process_stream_messages_once(
                SessionLocal, rc, settings=cfg, worker_id="seed-worker", block_ms=10, reclaim_stale=False
            )
            if proc == 0:
                break

        total_calls = db.query(Call).filter(Call.workspace_id == ws_id).count()
        total_events = db.query(CallEvent).filter(CallEvent.workspace_id == ws_id).count()
        total_findings = db.query(Finding).filter(Finding.workspace_id == ws_id, Finding.status != "SUPERSEDED").count()

    return {
        "accepted_events": batch_res.accepted_count,
        "total_calls": total_calls,
        "total_events": total_events,
        "total_findings": total_findings,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    summary = seed_demo(reset=args.reset)
    print(f"Seeded VeriCall demo workspace: {summary}")
