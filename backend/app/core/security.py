"""Security utilities: password hashing, JWT tokens, RBAC, and PII/secret redaction."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import bcrypt
import jwt
from backend.app.core.config import Settings, get_settings
from fastapi import Depends, Header, HTTPException, status
from pydantic import BaseModel


class Role(StrEnum):
    ADMINISTRATOR = "administrator"
    OPERATOR = "operator"
    REVIEWER = "reviewer"
    READ_ONLY = "read_only"


ROLE_PERMISSIONS: dict[Role, set[str]] = {
    Role.ADMINISTRATOR: {
        "events:write",
        "calls:read",
        "calls:replay",
        "findings:read",
        "findings:review",
        "policies:read",
        "policies:write",
        "policies:publish",
        "simulations:run",
        "benchmarks:run",
        "exports:read",
        "admin:read",
    },
    Role.OPERATOR: {
        "events:write",
        "calls:read",
        "calls:replay",
        "findings:read",
        "findings:review",
        "policies:read",
        "simulations:run",
        "benchmarks:run",
        "exports:read",
    },
    Role.REVIEWER: {
        "calls:read",
        "calls:replay",
        "findings:read",
        "findings:review",
        "policies:read",
        "exports:read",
    },
    Role.READ_ONLY: {
        "calls:read",
        "findings:read",
        "policies:read",
    },
}


class Principal(BaseModel):
    """Authenticated caller bound to a single workspace."""

    actor_id: str
    email: str | None = None
    workspace_id: str
    role: Role
    auth_method: str = "demo"

    def has_permission(self, permission: str) -> bool:
        return permission in ROLE_PERMISSIONS.get(self.role, set())


def hash_password(password: str) -> str:
    """Hash a password with bcrypt."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(
    actor_id: str,
    workspace_id: str,
    role: Role,
    email: str | None = None,
    settings: Settings | None = None,
) -> str:
    """Create a short-lived signed JWT."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": actor_id,
        "workspace_id": workspace_id,
        "role": role.value,
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=cfg.vericall_jwt_expire_minutes)).timestamp()),
    }
    return jwt.encode(payload, cfg.vericall_jwt_secret, algorithm=cfg.vericall_jwt_algorithm)


def decode_access_token(token: str, settings: Settings | None = None) -> Principal:
    """Decode and validate a JWT into a Principal."""
    cfg = settings or get_settings()
    try:
        decoded = jwt.decode(
            token,
            cfg.vericall_jwt_secret,
            algorithms=[cfg.vericall_jwt_algorithm],
        )
        return Principal(
            actor_id=str(decoded["sub"]),
            workspace_id=str(decoded["workspace_id"]),
            role=Role(decoded["role"]),
            email=decoded.get("email"),
            auth_method="jwt",
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
        ) from exc


# --- Sensitive Field & PII Redaction ---

_SENSITIVE_KEY_NAMES = {
    "password",
    "password_hash",
    "secret",
    "api_key",
    "apikey",
    "token",
    "bearer",
    "authorization",
    "otp",
    "pin",
    "cvv",
    "ssn",
    "pan",
    "card_number",
    "account_secret",
    "private_key",
}

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}(?!\w)")
_OTP_RE = re.compile(r"\b(?:otp|pin|code|cvv)\s*(?:is|:|=)?\s*\d{4,8}\b", re.IGNORECASE)
_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)


def redact_text(text: str) -> tuple[str, int]:
    """Redact common PII and secrets from text. Returns (redacted_text, redaction_count)."""
    count = 0
    result = text

    for pattern, replacement in (
        (_BEARER_RE, "Bearer [REDACTED_TOKEN]"),
        (_SSN_RE, "[REDACTED_SSN]"),
        (_OTP_RE, "[REDACTED_CODE]"),
        (_CARD_RE, "[REDACTED_CARD]"),
        (_EMAIL_RE, "[REDACTED_EMAIL]"),
        (_PHONE_RE, "[REDACTED_PHONE]"),
    ):
        result, n = pattern.subn(replacement, result)
        count += n
    return result, count


def redact_dict(obj: Any) -> Any:
    """Recursively redact sensitive keys and PII strings inside dicts/lists for safe logging/LLM."""
    if isinstance(obj, dict):
        sanitized: dict[str, Any] = {}
        for k, v in obj.items():
            if str(k).lower() in _SENSITIVE_KEY_NAMES:
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = redact_dict(v)
        return sanitized
    if isinstance(obj, list):
        return [redact_dict(item) for item in obj]
    if isinstance(obj, str):
        redacted, _ = redact_text(obj)
        return redacted
    return obj


# --- FastAPI Auth Dependencies ---


def get_current_principal(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    settings: Settings = Depends(get_settings),
) -> Principal:
    """Resolve authenticated Principal and enforce workspace boundary."""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        principal = decode_access_token(token, settings)
        if x_workspace_id and x_workspace_id != principal.workspace_id:
            # Cross-workspace access attempt: do not grant requested workspace
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Token is not authorized for requested workspace",
            )
        return principal

    if x_api_key:
        if x_api_key == settings.vericall_demo_api_key:
            ws = x_workspace_id or settings.vericall_default_workspace_id
            return Principal(
                actor_id="api_key_ingest",
                workspace_id=ws,
                role=Role.OPERATOR,
                auth_method="api_key",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
        )

    if settings.vericall_allow_unauthenticated_demo:
        ws = x_workspace_id or settings.vericall_default_workspace_id
        return Principal(
            actor_id="demo_admin",
            email="admin@vericall.local",
            workspace_id=ws,
            role=Role.ADMINISTRATOR,
            auth_method="demo",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
    )


def require_permission(permission: str):
    """Dependency factory enforcing RBAC permission."""

    def _checker(principal: Principal = Depends(get_current_principal)) -> Principal:
        if not principal.has_permission(permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: {permission}",
            )
        return principal

    return _checker
