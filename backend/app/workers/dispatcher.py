"""Transactional outbox dispatcher publishing durable PostgreSQL events to Redis Streams."""

from __future__ import annotations

import json
import random
import time
from datetime import timedelta
from typing import Any

import redis
from backend.app.core.config import Settings, get_settings
from backend.app.db.models import OutboxEvent, WorkerHeartbeat, utcnow
from backend.app.db.session import get_redis_client, get_session_factory
from backend.app.observability.logging import configure_logging, get_logger
from backend.app.observability.metrics import worker_failures_total
from sqlalchemy import select
from sqlalchemy.orm import Session

logger = get_logger(__name__)


def upsert_heartbeat(
    db: Session,
    *,
    worker_id: str,
    component_type: str,
    status: str = "HEALTHY",
    metadata: dict | None = None,
) -> None:
    hb = db.get(WorkerHeartbeat, worker_id)
    now = utcnow()
    if hb is None:
        hb = WorkerHeartbeat(
            worker_id=worker_id,
            component_type=component_type,
            status=status,
            metadata_json=metadata or {},
            last_heartbeat_at=now,
        )
        db.add(hb)
    else:
        hb.status = status
        hb.metadata_json = metadata or {}
        hb.last_heartbeat_at = now


def dispatch_outbox_batch(
    db: Session,
    redis_client: redis.Redis,
    *,
    settings: Settings | None = None,
    dispatcher_id: str = "dispatcher-1",
) -> tuple[int, int]:
    """Claim pending outbox rows with SKIP LOCKED, publish to Redis Streams, and mark published."""
    cfg = settings or get_settings()
    now = utcnow()

    stmt = (
        select(OutboxEvent)
        .where(
            OutboxEvent.published_at.is_(None),
            OutboxEvent.next_attempt_at <= now,
        )
        .order_by(OutboxEvent.created_at.asc())
        .limit(cfg.vericall_dispatcher_batch_size)
        .with_for_update(skip_locked=True)
    )
    rows = db.execute(stmt).scalars().all()
    published = 0
    failed = 0

    for row in rows:
        try:
            stream_fields: dict[Any, Any] = {
                "outbox_id": row.id,
                "workspace_id": row.workspace_id,
                "aggregate_id": row.aggregate_id,
                "message_type": row.message_type,
                "payload": json.dumps(row.payload_json),
            }
            redis_client.xadd(cfg.vericall_stream_key, stream_fields)
            row.published_at = utcnow()
            row.status = "PUBLISHED"
            row.last_error = None
            published += 1
        except Exception as exc:
            failed += 1
            row.retry_count += 1
            backoff_s = min(60.0, (0.5 * (2 ** min(row.retry_count, 6))) + random.uniform(0.0, 0.25))
            row.next_attempt_at = utcnow() + timedelta(seconds=backoff_s)
            row.last_error = str(exc)[:500]
            worker_failures_total.labels(component="dispatcher", error_type="redis_publish").inc()
            logger.warning("Outbox publish failed for %s: %s", row.id, exc)

    upsert_heartbeat(
        db,
        worker_id=dispatcher_id,
        component_type="dispatcher",
        status="DEGRADED" if failed > 0 else "HEALTHY",
        metadata={"last_published": published, "last_failed": failed},
    )
    db.commit()
    return published, failed


def run_dispatcher_loop(dispatcher_id: str = "dispatcher-1") -> None:
    """Continuous outbox dispatcher process loop."""
    cfg = get_settings()
    configure_logging(cfg.vericall_log_level)
    SessionLocal = get_session_factory()
    logger.info("Starting outbox dispatcher %s", dispatcher_id)

    while True:
        redis_client = get_redis_client(cfg)
        try:
            with SessionLocal() as db:
                published, failed = dispatch_outbox_batch(
                    db, redis_client, settings=cfg, dispatcher_id=dispatcher_id
                )
            if published == 0 and failed == 0:
                time.sleep(cfg.vericall_dispatcher_poll_seconds)
        except Exception as exc:
            worker_failures_total.labels(component="dispatcher", error_type="loop_error").inc()
            logger.error("Dispatcher loop error: %s", exc)
            time.sleep(1.0)
