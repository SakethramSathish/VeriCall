"""SQLAlchemy declarative base and shared column types."""

from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Base ORM class for VeriCall models."""


# Native JSONB on PostgreSQL; standard JSON fallback for SQLite unit tests.
JSONBType = JSON().with_variant(JSONB(), "postgresql")
