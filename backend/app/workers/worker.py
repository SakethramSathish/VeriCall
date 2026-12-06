"""Verification worker consuming Redis Streams, persisting findings atomically, then ACKing."""

from __future__ import annotations

import hashlib
import json
import os
import time
import traceback
from datetime import datetime
from typing import Any, cast

import redis
from backend.app.core.config import Settings, get_settings
from backend.app.db.models import DeadLetterEvent, utcnow
from backend.app.db.session import get_redis_client, get_session_factory
from backend.app.observability.logging import configure_logging, get_logger
from backend.app.observability.metrics import queue_lag_seconds, worker_failures_total
from backend.app.verification.service import verify_call_in_transaction
from backend.app.workers.dispatcher import upsert_heartbeat
from sqlalchemy.orm import Session, sessionmaker

logger = get_logger(__name__)


def ensure_consumer_group(redis_client: redis.Redis, stream_key: str, group_name: str) -> None:
    """Create Redis consumer group idempotently."""
    try:
        redis_client.xgroup_create(stream_key, group_name, id="0", mkstream=True)
    except redis.ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _reclaim_stale_pending(
    redis_client: redis.Redis,
    stream_key: str,
    group_name: str,
    consumer_name: str,
    min_idle_ms: int = 15000,
    count: int = 10,
) -> list[tuple[str, dict[str, str]]]:
    """Reclaim pending messages from crashed workers."""
    try:
        res = cast(
            Any,
            redis_client.xautoclaim(
                stream_key,
                group_name,
                consumer_name,
                min_idle_time=min_idle_ms,
                start_id="0-0",
                count=count,
            ),
        )
        # redis-py xautoclaim returns (next_start_id, [(msg_id, fields), ...], [deleted])
        if isinstance(res, tuple | list) and len(res) >= 2:
            return list(res[1])
    except Exception:
        # Fallback if FakeRedis / older server lacks XAUTOCLAIM
        try:
            pending = cast(
                list[dict[str, Any]],
                redis_client.xpending_range(
                    stream_key, group_name, min="-", max="+", count=count
                ),
            )
            stale_ids = [
                p["message_id"]
                for p in pending
                if p.get("time_since_delivered", 0) >= min_idle_ms
            ]
            if stale_ids:
                claimed = cast(
                    Any,
                    redis_client.xclaim(
                        stream_key, group_name, consumer_name, min_idle_time=min_idle_ms, message_ids=stale_ids
                    ),
                )
                return list(claimed)
        except Exception:
            return []
    return []


def _record_dead_letter(
    db: Session,
    redis_client: redis.Redis,
    *,
    cfg: Settings,
    msg_id: str,
    fields: dict[str, str],
    exc: Exception,
    retry_count: int,
) -> None:
    tb_str = traceback.format_exc()
    tb_hash = hashlib.sha256(tb_str.encode("utf-8")).hexdigest()
    payload = json.loads(fields.get("payload", "{}"))
    workspace_id = fields.get("workspace_id") or payload.get("workspace_id", "ws_demo")
    dlq_row = DeadLetterEvent(
        workspace_id=workspace_id,
        event_id=payload.get("event_id"),
        call_id=payload.get("external_call_id"),
        stream_message_id=msg_id,
        payload_json=payload,
        error_message=str(exc)[:1000],
        traceback_hash=tb_hash,
        retry_count=retry_count,
        status="OPEN",
    )
    db.add(dlq_row)
    db.commit()
    try:
        redis_client.xadd(
            cfg.vericall_dlq_stream_key,
            {
                "original_msg_id": msg_id,
                "workspace_id": workspace_id,
                "error": str(exc)[:300],
                "traceback_hash": tb_hash,
                "payload": fields.get("payload", "{}"),
            },
        )
    except Exception:
        pass


def process_stream_messages_once(
    SessionLocal: sessionmaker[Session],
    redis_client: redis.Redis,
    *,
    settings: Settings | None = None,
    worker_id: str = "worker-1",
    block_ms: int = 100,
    reclaim_stale: bool = True,
) -> tuple[int, int]:
    """Consume one batch from Redis Streams; commit PostgreSQL first, then XACK."""
    cfg = settings or get_settings()
    ensure_consumer_group(redis_client, cfg.vericall_stream_key, cfg.vericall_consumer_group)

    entries: list[tuple[str, dict[str, str]]] = []
    if reclaim_stale:
        entries.extend(
            _reclaim_stale_pending(
                redis_client,
                cfg.vericall_stream_key,
                cfg.vericall_consumer_group,
                worker_id,
            )
        )

    read_resp = cast(
        Any,
        redis_client.xreadgroup(
            groupname=cfg.vericall_consumer_group,
            consumername=worker_id,
            streams={cfg.vericall_stream_key: ">"},
            count=cfg.vericall_worker_batch_size,
            block=block_ms,
        ),
    )
    if read_resp:
        for _stream_name, msgs in read_resp:
            entries.extend(msgs)

    processed = 0
    failed = 0

    for msg_id, fields in entries:
        payload = json.loads(fields.get("payload", "{}"))
        workspace_id = fields.get("workspace_id") or payload.get("workspace_id")
        call_db_id = payload.get("call_db_id")
        seq_no = payload.get("sequence_no")

        # Observe queue lag
        ingested_raw = payload.get("ingested_at")
        if ingested_raw and workspace_id:
            try:
                ingested_dt = datetime.fromisoformat(ingested_raw)
                lag = max(0.0, (utcnow() - ingested_dt).total_seconds())
                queue_lag_seconds.labels(workspace_id=workspace_id).set(lag)
            except Exception:
                pass

        with SessionLocal() as db:
            try:
                if not workspace_id or not call_db_id:
                    raise ValueError(f"Malformed stream message payload: {payload}")

                verify_call_in_transaction(
                    db,
                    workspace_id=workspace_id,
                    call_db_id=call_db_id,
                    trigger_reason="stream_processing",
                    trigger_event_id=payload.get("event_id"),
                    trigger_sequence_no=int(seq_no) if seq_no is not None else None,
                    settings=cfg,
                    actor_id=worker_id,
                    request_id=f"msg_{msg_id}",
                )
                upsert_heartbeat(
                    db,
                    worker_id=worker_id,
                    component_type="worker",
                    status="HEALTHY",
                    metadata={"last_msg_id": msg_id},
                )
                # Commit PostgreSQL BEFORE Redis XACK (crash-safe at-least-once + idempotency)
                db.commit()
                redis_client.xack(cfg.vericall_stream_key, cfg.vericall_consumer_group, msg_id)
                processed += 1
            except Exception as exc:
                db.rollback()
                failed += 1
                worker_failures_total.labels(component="worker", error_type="verify_error").inc()
                retry_key = f"vericall:retry:{msg_id}"
                retries = int(cast(Any, redis_client.incr(retry_key)))
                redis_client.expire(retry_key, 3600)
                logger.error("Worker error processing %s (attempt %d): %s", msg_id, retries, exc)
                if retries >= cfg.vericall_max_retry_attempts:
                    with SessionLocal() as dlq_db:
                        _record_dead_letter(
                            dlq_db,
                            redis_client,
                            cfg=cfg,
                            msg_id=msg_id,
                            fields=fields,
                            exc=exc,
                            retry_count=retries,
                        )
                    redis_client.xack(cfg.vericall_stream_key, cfg.vericall_consumer_group, msg_id)

    if not entries:
        with SessionLocal() as db:
            upsert_heartbeat(
                db,
                worker_id=worker_id,
                component_type="worker",
                status="HEALTHY",
                metadata={"idle": True},
            )
            db.commit()

    return processed, failed


def run_worker_loop(worker_id: str | None = None) -> None:
    """Continuous verification worker process loop."""
    cfg = get_settings()
    configure_logging(cfg.vericall_log_level)
    wid = worker_id or f"worker-{os.environ.get('HOSTNAME', 'local')}"
    SessionLocal = get_session_factory()
    logger.info("Starting verification worker %s", wid)

    while True:
        redis_client = get_redis_client(cfg)
        try:
            process_stream_messages_once(
                SessionLocal,
                redis_client,
                settings=cfg,
                worker_id=wid,
                block_ms=250,
            )
        except Exception as exc:
            worker_failures_total.labels(component="worker", error_type="loop_error").inc()
            logger.error("Worker loop error: %s", exc)
            time.sleep(1.0)
