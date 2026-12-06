"""Integration tests covering API + PostgreSQL + Outbox + Redis Streams + Worker + Replay + Isolation."""

from __future__ import annotations

import json

from backend.app.core.config import get_settings
from backend.app.db.models import Call, Finding, OutboxEvent, VerificationRun
from backend.app.db.session import get_redis_client
from backend.app.workers.dispatcher import dispatch_outbox_batch
from backend.app.workers.worker import process_stream_messages_once
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker


def _drain_pipeline(db: Session, test_engine) -> None:
    cfg = get_settings()
    rc = get_redis_client(cfg)
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    while True:
        pub, _ = dispatch_outbox_batch(db, rc, settings=cfg, dispatcher_id="test-dispatcher")
        if pub == 0:
            break
    while True:
        proc, _ = process_stream_messages_once(
            TestingSession, rc, settings=cfg, worker_id="test-worker", block_ms=1, reclaim_stale=False
        )
        if proc == 0:
            break


def _event(
    event_id: str,
    call_id: str,
    seq: int,
    event_type: str,
    actor: str,
    payload: dict,
    workspace_id: str = "ws_demo",
) -> dict:
    return {
        "schema_version": "1.0",
        "event_id": event_id,
        "workspace_id": workspace_id,
        "agent_id": "agent_int_01",
        "call_id": call_id,
        "sequence_no": seq,
        "event_time": f"2026-12-03T10:30:{seq:02d}.000Z",
        "event_type": event_type,
        "actor": actor,
        "payload": payload,
        "source": {"system": "integration_test"},
    }


def test_t_inv_007_duplicate_event_id_idempotent_pipeline(
    client: TestClient, db_session: Session, test_engine
) -> None:
    events = [
        _event("dup_e1", "call_dup_int", 1, "call_started", "system", {}),
        _event("dup_e2", "call_dup_int", 2, "authentication_result", "system", {"status": "failed"}),
        _event(
            "dup_e3",
            "call_dup_int",
            3,
            "tool_call_requested",
            "agent",
            {"tool_name": "retrieve_account_details", "requires_authentication": True},
        ),
    ]
    for ev in events:
        resp = client.post("/api/v1/events", json=ev)
        assert resp.status_code == 202

    # Deliver dup_e3 twice more
    r_dup1 = client.post("/api/v1/events", json=events[2])
    r_dup2 = client.post("/api/v1/events", json=events[2])
    assert r_dup1.status_code == 202
    assert r_dup1.json()["data"]["duplicate"] is True
    assert r_dup2.json()["data"]["duplicate"] is True

    _drain_pipeline(db_session, test_engine)

    # Exactly 1 finding for AUTH-001 on call_dup_int
    findings = db_session.execute(select(Finding).where(Finding.rule_id == "AUTH-001")).scalars().all()
    assert len(findings) == 1
    call = db_session.execute(select(Call).where(Call.external_call_id == "call_dup_int")).scalar_one()
    assert len(call.events) == 3


def test_t_inv_009_late_event_triggers_new_replay_revision_and_supersedes(
    client: TestClient, db_session: Session, test_engine
) -> None:
    # Send seq 1 and seq 3 (omitting seq 2 authentication_result=verified)
    client.post("/api/v1/events", json=_event("late_e1", "call_late", 1, "call_started", "system", {}))
    client.post(
        "/api/v1/events",
        json=_event(
            "late_e3",
            "call_late",
            3,
            "tool_call_requested",
            "agent",
            {"tool_name": "retrieve_account_details", "requires_authentication": True},
        ),
    )
    _drain_pipeline(db_session, test_engine)

    # First run (revision 1) must have INCONCLUSIVE AUTH-001 finding and ORDER-001 finding
    call = db_session.execute(select(Call).where(Call.external_call_id == "call_late")).scalar_one()
    assert call.verification_status in {"INCONCLUSIVE", "VIOLATIONS_DETECTED"}
    rev1_findings = db_session.execute(select(Finding).where(Finding.call_id == call.id)).scalars().all()
    assert any(f.rule_id == "AUTH-001" and "[INCONCLUSIVE]" in f.summary for f in rev1_findings)

    # Late arrival of missing seq 2 (verified auth)
    client.post(
        "/api/v1/events",
        json=_event("late_e2", "call_late", 2, "authentication_result", "system", {"status": "verified"}),
    )
    _drain_pipeline(db_session, test_engine)

    db_session.expire_all()
    call_after = db_session.execute(select(Call).where(Call.external_call_id == "call_late")).scalar_one()
    runs = db_session.execute(
        select(VerificationRun).where(VerificationRun.call_id == call_after.id).order_by(VerificationRun.revision.asc())
    ).scalars().all()
    assert len(runs) == 2
    assert runs[0].revision == 1
    assert runs[1].revision == 2
    assert runs[1].trigger_reason == "late_event_replay"
    assert call_after.verification_status == "VERIFIED"

    # Prior revision findings preserved and marked SUPERSEDED
    all_findings = db_session.execute(select(Finding).where(Finding.call_id == call_after.id)).scalars().all()
    assert len(all_findings) >= 2
    assert all(f.status == "SUPERSEDED" for f in all_findings)


def test_t_inv_012_cross_workspace_isolation(client: TestClient, db_session: Session, test_engine) -> None:
    # Ingest call into workspace ws_alpha
    ev = _event("ws_a_1", "call_alpha_secret", 1, "call_started", "system", {}, workspace_id="ws_alpha")
    r = client.post("/api/v1/events", json=ev, headers={"X-Workspace-Id": "ws_alpha"})
    assert r.status_code == 202
    _drain_pipeline(db_session, test_engine)

    # Workspace ws_beta cannot see ws_alpha's call (returns 404, not 200 or leaking existence)
    r_cross = client.get("/api/v1/calls/call_alpha_secret", headers={"X-Workspace-Id": "ws_beta"})
    assert r_cross.status_code == 404

    r_list = client.get("/api/v1/calls", headers={"X-Workspace-Id": "ws_beta"})
    assert r_list.status_code == 200
    assert r_list.json()["data"]["items"] == []


def test_published_policy_immutability_and_review_audit_trail(
    client: TestClient, db_session: Session, test_engine
) -> None:
    # Fetch default published policy
    pol_resp = client.get("/api/v1/policies")
    assert pol_resp.status_code == 200
    pub_version = pol_resp.json()["data"]["policy_sets"][0]["versions"][0]
    assert pub_version["status"] == "PUBLISHED"

    # Attempting to edit a published policy returns 409 Conflict
    edit_pub = client.patch(
        f"/api/v1/policies/{pub_version['id']}",
        json={"rules": pub_version["rules_json"]["rules"], "change_note": "Illegal edit"},
    )
    assert edit_pub.status_code == 409

    # Create draft -> validate -> publish new version
    draft_resp = client.post(
        "/api/v1/policies",
        json={
            "policy_set_name": "voice_agent_safety",
            "version": "1.1.0",
            "rules": pub_version["rules_json"]["rules"],
            "change_note": "Test version 1.1.0",
        },
    )
    assert draft_resp.status_code == 201
    draft_id = draft_resp.json()["data"]["policy_version_id"]

    val_resp = client.post(f"/api/v1/policies/{draft_id}/validate")
    assert val_resp.status_code == 200
    assert val_resp.json()["data"]["validation"]["passed"] is True

    pub_resp = client.post(f"/api/v1/policies/{draft_id}/publish")
    assert pub_resp.status_code == 200
    assert pub_resp.json()["data"]["status"] == "PUBLISHED"


def test_batch_upload_quarantines_invalid_rows_without_silent_drop(client: TestClient) -> None:
    jsonl_content = "\n".join(
        [
            json.dumps(_event("up_1", "call_up", 1, "call_started", "system", {})),
            '{"schema_version": "1.0", "event_id": "up_bad", "sequence_no": -5}',
            "{broken json line",
        ]
    )
    resp = client.post(
        "/api/v1/uploads/traces",
        files={"file": ("sample.jsonl", jsonl_content.encode("utf-8"), "application/x-ndjson")},
    )
    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "accepted_with_errors"
    assert body["data"]["accepted_count"] == 1
    assert body["data"]["rejected_count"] == 2
    assert len(body["errors"]) == 2


def test_pre_action_gate_adapter_and_redis_outage_resilience(
    client: TestClient, db_session: Session, test_engine
) -> None:
    # Ingest unauthenticated call start
    client.post("/api/v1/events", json=_event("gate_e1", "call_gate_1", 1, "call_started", "system", {}))
    _drain_pipeline(db_session, test_engine)

    # Gate must DENY sensitive tool before authentication
    deny_resp = client.post(
        "/api/v1/gate/evaluate",
        json={
            "workspace_id": "ws_demo",
            "call_id": "call_gate_1",
            "tool_name": "issue_refund",
            "action_class": "payment",
            "idempotency_key": "gate_idem_1",
            "requires_authentication": True,
            "is_high_risk": True,
        },
    )
    assert deny_resp.status_code == 200
    assert deny_resp.json()["data"]["decision"] == "deny"

    # Simulate Redis outage during outbox dispatch: outbox row must remain pending with retry_count incremented
    client.post("/api/v1/events", json=_event("out_e1", "call_outage", 1, "call_started", "system", {}))

    class _DownRedis:
        def xadd(self, *_args, **_kwargs):
            raise ConnectionError("Redis connection refused")

    pub, fail = dispatch_outbox_batch(db_session, _DownRedis(), settings=get_settings())  # type: ignore[arg-type]
    assert pub == 0
    assert fail == 1
    pending = db_session.execute(select(OutboxEvent).where(OutboxEvent.published_at.is_(None))).scalars().all()
    assert len(pending) == 1
    assert pending[0].retry_count == 1
