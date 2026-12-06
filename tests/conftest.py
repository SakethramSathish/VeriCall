"""Pytest configuration and shared fixtures using real PostgreSQL (vericall_test) when available."""

from __future__ import annotations

import os
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

# Set test environment defaults before importing app modules
os.environ.setdefault("VERICALL_ENV", "test")
os.environ.setdefault("VERICALL_USE_FAKEREDIS", "true")
os.environ.setdefault("VERICALL_LLM_PROVIDER", "disabled")
os.environ.setdefault("VERICALL_ALLOW_UNAUTHENTICATED_DEMO", "true")

from backend.app.core.config import get_settings
from backend.app.db.base import Base
from backend.app.db.session import get_db, get_redis_client
from backend.app.main import app


def _resolve_test_db_url() -> str:
    env_url = os.environ.get("TEST_DATABASE_URL")
    if env_url:
        return env_url
    pg_url = "postgresql+psycopg://vericall@localhost:5432/vericall_test"
    try:
        eng = create_engine(pg_url, pool_pre_ping=True)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        eng.dispose()
        return pg_url
    except Exception:
        return "sqlite:///./.local_runtime_test.db"


TEST_DB_URL = _resolve_test_db_url()
os.environ["DATABASE_URL"] = TEST_DB_URL
get_settings.cache_clear()


@pytest.fixture(scope="session")
def test_engine():
    connect_args = {"check_same_thread": False} if TEST_DB_URL.startswith("sqlite") else {}
    engine = create_engine(TEST_DB_URL, connect_args=connect_args, future=True)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture()
def db_session(test_engine) -> Generator[Session, None, None]:
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    # Clean tables between tests while preserving schema
    with TestingSession() as clean_db:
        for table in reversed(Base.metadata.sorted_tables):
            clean_db.execute(table.delete())
        clean_db.commit()

    # Flush FakeRedis between tests
    rc = get_redis_client(get_settings())
    rc.flushall()

    session = TestingSession()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db_session: Session, test_engine) -> Generator[TestClient, None, None]:
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _override_get_db():
        s = TestingSession()
        try:
            yield s
        finally:
            s.close()

    import backend.app.db.session as sess_mod

    sess_mod.get_engine.cache_clear()
    sess_mod.get_session_factory.cache_clear()
    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()
