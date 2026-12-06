"""Database engine, session factory, and Redis client helpers."""

from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache

import redis
from backend.app.core.config import Settings, get_settings
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker


def create_db_engine(database_url: str | None = None) -> Engine:
    """Create SQLAlchemy engine with pool pre-ping."""
    cfg = get_settings()
    url = database_url or cfg.database_url
    connect_args: dict[str, object] = {}
    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        return create_engine(url, connect_args=connect_args, future=True)
    return create_engine(
        url,
        pool_size=20,
        max_overflow=20,
        pool_pre_ping=True,
        future=True,
    )


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_db_engine()


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a DB session."""
    SessionLocal = get_session_factory()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_health(db: Session) -> bool:
    """Verify PostgreSQL connectivity."""
    db.execute(text("SELECT 1"))
    return True


_FAKE_REDIS_INSTANCE: redis.Redis | None = None


def get_redis_client(settings: Settings | None = None) -> redis.Redis:
    """Return Redis client (or FakeRedis if VERICALL_USE_FAKEREDIS=true)."""
    global _FAKE_REDIS_INSTANCE
    cfg = settings or get_settings()
    if cfg.vericall_use_fakeredis:
        if _FAKE_REDIS_INSTANCE is None:
            import fakeredis

            _FAKE_REDIS_INSTANCE = fakeredis.FakeRedis(decode_responses=True)
        return _FAKE_REDIS_INSTANCE
    return redis.Redis.from_url(cfg.redis_url, decode_responses=True, socket_timeout=5.0)
