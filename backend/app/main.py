"""FastAPI application entrypoint with request ID tracing, error envelopes, and CORS."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from backend.app.api.routes import router as v1_router
from backend.app.core.config import get_settings
from backend.app.observability.logging import configure_logging


@asynccontextmanager
async def lifespan(_app: FastAPI):
    cfg = get_settings()
    configure_logging(cfg.vericall_log_level)
    yield


app = FastAPI(
    title="VeriCall — Autonomous Voice Agent Safety & Invariant Verification Platform",
    version="1.0.0",
    description="Deterministic safety verification, event timeline reconstruction, and optional AI semantic audit.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    req_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:16]}"
    request.state.request_id = req_id
    response = await call_next(request)
    response.headers["X-Request-Id"] = req_id
    return response


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    req_id = getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:12]}")
    if isinstance(exc.detail, dict):
        error_body = exc.detail
    else:
        error_body = {
            "code": f"HTTP_{exc.status_code}",
            "message": str(exc.detail),
            "field_errors": [],
        }
    return JSONResponse(
        status_code=exc.status_code,
        content={"request_id": req_id, "status": "error", "error": error_body},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    req_id = getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:12]}")
    field_errors = [
        {
            "field": ".".join(str(p) for p in err.get("loc", [])),
            "reason": str(err.get("msg", "validation error")),
        }
        for err in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={
            "request_id": req_id,
            "status": "error",
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "Request validation failed",
                "field_errors": field_errors,
            },
        },
    )


app.include_router(v1_router)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": "vericall-api",
        "version": "1.0.0",
        "docs": "/docs",
        "health": "/api/v1/health/ready",
    }
