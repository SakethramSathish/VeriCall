"""Standardized API response and error envelopes (PRD Section 17.1)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class FieldError(BaseModel):
    field: str
    reason: str
    row: int | None = None
    code: str | None = None


class ApiErrorDetail(BaseModel):
    code: str
    message: str
    field_errors: list[FieldError] = Field(default_factory=list)


class ApiResponse(BaseModel):
    request_id: str
    status: str
    data: Any = None
    errors: list[dict[str, Any]] = Field(default_factory=list)


class ApiErrorResponse(BaseModel):
    request_id: str
    status: str = "error"
    error: ApiErrorDetail
