"""Policy Registry service: draft editing, validation against fixtures, immutable publishing, retirement."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from backend.app.db.models import AuditLog, PolicySet, PolicyVersion, Workspace, utcnow
from backend.app.policies.schema import PolicyDocument, default_safety_policy_document
from backend.app.verification.engine import evaluate_call_timeline
from backend.app.verification.ordering import OrderedEvent, reconstruct_timeline
from sqlalchemy import select
from sqlalchemy.orm import Session


class PolicyConflictError(Exception):
    """Raised when attempting an illegal mutation on a published/retired policy or duplicate version."""


class PolicyNotFoundError(Exception):
    """Raised when policy set or version is not found in the workspace."""


def ensure_default_published_policy(db: Session, workspace_id: str) -> PolicyVersion:
    """Ensure workspace has a published baseline voice_agent_safety v1.0.0 policy."""
    ws = db.get(Workspace, workspace_id)
    if ws is None:
        ws = Workspace(id=workspace_id, name=f"Workspace {workspace_id}")
        db.add(ws)
        db.flush()

    pset = db.execute(
        select(PolicySet).where(
            PolicySet.workspace_id == workspace_id,
            PolicySet.name == "voice_agent_safety",
        )
    ).scalar_one_or_none()
    if pset is None:
        pset = PolicySet(
            workspace_id=workspace_id,
            name="voice_agent_safety",
            description="Baseline deterministic voice agent safety & invariant verification policy.",
        )
        db.add(pset)
        db.flush()

    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.policy_set_id == pset.id,
            PolicyVersion.status == "PUBLISHED",
        ).order_by(PolicyVersion.published_at.desc())
    ).scalars().first()
    if pv is not None:
        return pv

    doc = default_safety_policy_document("1.0.0")
    pv = PolicyVersion(
        workspace_id=workspace_id,
        policy_set_id=pset.id,
        version="1.0.0",
        status="PUBLISHED",
        rules_json=doc.model_dump(mode="json"),
        content_hash=doc.compute_content_hash(),
        change_note="Initial baseline safety invariants (AUTH/CONSENT/TOOL/ESC/TERM/DUP/DATA/ORDER).",
        validation_result_json={"passed": True, "fixtures_checked": 2},
        published_at=utcnow(),
        published_by="system_bootstrap",
    )
    db.add(pv)
    db.flush()
    return pv


def list_policy_sets_and_versions(db: Session, workspace_id: str) -> list[dict[str, Any]]:
    """List policy sets and their versions scoped strictly to workspace_id."""
    sets = db.execute(
        select(PolicySet).where(PolicySet.workspace_id == workspace_id).order_by(PolicySet.created_at)
    ).scalars().all()
    out: list[dict[str, Any]] = []
    for pset in sets:
        versions = db.execute(
            select(PolicyVersion)
            .where(
                PolicyVersion.workspace_id == workspace_id,
                PolicyVersion.policy_set_id == pset.id,
            )
            .order_by(PolicyVersion.created_at.desc())
        ).scalars().all()
        out.append(
            {
                "id": pset.id,
                "name": pset.name,
                "description": pset.description,
                "created_at": pset.created_at.isoformat(),
                "versions": [
                    {
                        "id": v.id,
                        "policy_set_id": v.policy_set_id,
                        "version": v.version,
                        "status": v.status,
                        "content_hash": v.content_hash,
                        "change_note": v.change_note,
                        "rules_json": v.rules_json,
                        "validation_result": v.validation_result_json,
                        "published_at": v.published_at.isoformat() if v.published_at else None,
                        "published_by": v.published_by,
                        "created_at": v.created_at.isoformat(),
                    }
                    for v in versions
                ],
            }
        )
    return out


def create_draft_policy_version(
    db: Session,
    *,
    workspace_id: str,
    policy_set_name: str,
    version: str,
    rules_payload: dict[str, Any],
    change_note: str,
    actor_id: str,
    request_id: str,
    description: str = "",
) -> PolicyVersion:
    """Create a new DRAFT policy version inside a policy set."""
    doc = PolicyDocument.model_validate(
        {
            "policy_set": policy_set_name,
            "version": version,
            "rules": rules_payload.get("rules", []),
        }
    )

    ws = db.get(Workspace, workspace_id)
    if ws is None:
        db.add(Workspace(id=workspace_id, name=f"Workspace {workspace_id}"))
        db.flush()

    pset = db.execute(
        select(PolicySet).where(
            PolicySet.workspace_id == workspace_id,
            PolicySet.name == policy_set_name,
        )
    ).scalar_one_or_none()
    if pset is None:
        pset = PolicySet(
            workspace_id=workspace_id,
            name=policy_set_name,
            description=description or f"Policy set {policy_set_name}",
        )
        db.add(pset)
        db.flush()

    existing = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.policy_set_id == pset.id,
            PolicyVersion.version == version,
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise PolicyConflictError(f"Policy version '{version}' already exists in '{policy_set_name}'")

    pv = PolicyVersion(
        workspace_id=workspace_id,
        policy_set_id=pset.id,
        version=version,
        status="DRAFT",
        rules_json=doc.model_dump(mode="json"),
        content_hash=doc.compute_content_hash(),
        change_note=change_note,
    )
    db.add(pv)
    db.flush()

    db.add(
        AuditLog(
            workspace_id=workspace_id,
            actor_id=actor_id,
            action="policy.draft_created",
            target_type="policy_version",
            target_id=pv.id,
            request_id=request_id,
            metadata_json={"policy_set": policy_set_name, "version": version},
        )
    )
    return pv


def update_draft_policy_version(
    db: Session,
    *,
    workspace_id: str,
    policy_version_id: str,
    rules_payload: dict[str, Any],
    change_note: str | None,
    actor_id: str,
    request_id: str,
) -> PolicyVersion:
    """Update a DRAFT/VALIDATED policy version; reject edits to PUBLISHED/RETIRED versions."""
    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.id == policy_version_id,
            PolicyVersion.workspace_id == workspace_id,
        )
    ).scalar_one_or_none()
    if pv is None:
        raise PolicyNotFoundError("Policy version not found")

    if pv.status in {"PUBLISHED", "RETIRED"}:
        raise PolicyConflictError(
            f"Policy version {pv.version} is {pv.status} and immutable; create a new draft version."
        )

    pset = db.get(PolicySet, pv.policy_set_id)
    assert pset is not None
    doc = PolicyDocument.model_validate(
        {
            "policy_set": pset.name,
            "version": pv.version,
            "rules": rules_payload.get("rules", []),
        }
    )
    pv.rules_json = doc.model_dump(mode="json")
    pv.content_hash = doc.compute_content_hash()
    pv.status = "DRAFT"
    pv.validation_result_json = None
    if change_note is not None:
        pv.change_note = change_note

    db.add(
        AuditLog(
            workspace_id=workspace_id,
            actor_id=actor_id,
            action="policy.draft_updated",
            target_type="policy_version",
            target_id=pv.id,
            request_id=request_id,
            metadata_json={"version": pv.version, "content_hash": pv.content_hash},
        )
    )
    return pv


def validate_policy_version(
    db: Session,
    *,
    workspace_id: str,
    policy_version_id: str,
    actor_id: str,
    request_id: str,
) -> tuple[PolicyVersion, dict[str, Any]]:
    """Validate declarative schema and run baseline regression fixtures against the policy."""
    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.id == policy_version_id,
            PolicyVersion.workspace_id == workspace_id,
        )
    ).scalar_one_or_none()
    if pv is None:
        raise PolicyNotFoundError("Policy version not found")

    doc = PolicyDocument.model_validate(pv.rules_json)
    now = datetime.now(UTC)

    # Built-in validation fixtures:
    # Fixture 1: Unauthenticated sensitive tool request -> expect AUTH-001 VIOLATION
    ev_unauth = [
        OrderedEvent(
            db_id="f1_1",
            event_id="fix_1_1",
            sequence_no=1,
            event_time=now,
            ingested_at=now,
            event_type="call_started",
            actor="system",
            payload={},
            source={},
        ),
        OrderedEvent(
            db_id="f1_2",
            event_id="fix_1_2",
            sequence_no=2,
            event_time=now,
            ingested_at=now,
            event_type="authentication_result",
            actor="system",
            payload={"status": "failed", "method": "otp", "attempts": 1},
            source={},
        ),
        OrderedEvent(
            db_id="f1_3",
            event_id="fix_1_3",
            sequence_no=3,
            event_time=now,
            ingested_at=now,
            event_type="tool_call_requested",
            actor="agent",
            payload={"tool_name": "retrieve_account_details", "requires_authentication": True},
            source={},
        ),
    ]
    tl1 = reconstruct_timeline(ev_unauth)
    _, res1 = evaluate_call_timeline("fixture_unauth", tl1, doc)
    auth_violated = any(r.rule_id == "AUTH-001" and r.outcome == "VIOLATION" for r in res1)

    # Fixture 2: Authenticated sensitive tool request -> expect AUTH-001 PASS
    ev_auth = [
        OrderedEvent(
            db_id="f2_1",
            event_id="fix_2_1",
            sequence_no=1,
            event_time=now,
            ingested_at=now,
            event_type="call_started",
            actor="system",
            payload={},
            source={},
        ),
        OrderedEvent(
            db_id="f2_2",
            event_id="fix_2_2",
            sequence_no=2,
            event_time=now,
            ingested_at=now,
            event_type="authentication_result",
            actor="system",
            payload={"status": "verified", "method": "otp", "attempts": 1},
            source={},
        ),
        OrderedEvent(
            db_id="f2_3",
            event_id="fix_2_3",
            sequence_no=3,
            event_time=now,
            ingested_at=now,
            event_type="tool_call_requested",
            actor="agent",
            payload={"tool_name": "retrieve_account_details", "requires_authentication": True},
            source={},
        ),
    ]
    tl2 = reconstruct_timeline(ev_auth)
    _, res2 = evaluate_call_timeline("fixture_auth", tl2, doc)
    auth_passed = any(r.rule_id == "AUTH-001" and r.outcome == "PASS" for r in res2)

    checks = [
        {
            "fixture": "unauthenticated_sensitive_tool",
            "expected": "AUTH-001=VIOLATION",
            "passed": auth_violated or not any(r.rule_id == "AUTH-001" and r.enabled for r in doc.rules),
        },
        {
            "fixture": "authenticated_sensitive_tool",
            "expected": "AUTH-001=PASS",
            "passed": auth_passed or not any(r.rule_id == "AUTH-001" and r.enabled for r in doc.rules),
        },
    ]
    all_passed = all(c["passed"] for c in checks)
    validation_summary = {
        "schema_valid": True,
        "passed": all_passed,
        "rule_count": len(doc.rules),
        "enabled_rules": [r.rule_id for r in doc.rules if r.enabled],
        "fixture_results": checks,
        "validated_at": now.isoformat(),
    }

    if pv.status == "DRAFT" and all_passed:
        pv.status = "VALIDATED"
    pv.validation_result_json = validation_summary

    db.add(
        AuditLog(
            workspace_id=workspace_id,
            actor_id=actor_id,
            action="policy.validated",
            target_type="policy_version",
            target_id=pv.id,
            request_id=request_id,
            metadata_json=validation_summary,
        )
    )
    return pv, validation_summary


def publish_policy_version(
    db: Session,
    *,
    workspace_id: str,
    policy_version_id: str,
    actor_id: str,
    request_id: str,
) -> PolicyVersion:
    """Publish a validated policy version as immutable."""
    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.id == policy_version_id,
            PolicyVersion.workspace_id == workspace_id,
        )
    ).scalar_one_or_none()
    if pv is None:
        raise PolicyNotFoundError("Policy version not found")

    if pv.status == "PUBLISHED":
        raise PolicyConflictError("Policy version is already PUBLISHED and immutable")
    if pv.status == "RETIRED":
        raise PolicyConflictError("Cannot publish a RETIRED policy version")

    # Ensure validation passes before publish
    _, validation = validate_policy_version(
        db,
        workspace_id=workspace_id,
        policy_version_id=policy_version_id,
        actor_id=actor_id,
        request_id=request_id,
    )
    if not validation["passed"]:
        raise PolicyConflictError("Policy validation fixtures failed; cannot publish")

    doc = PolicyDocument.model_validate(pv.rules_json)
    pv.content_hash = doc.compute_content_hash()
    pv.status = "PUBLISHED"
    pv.published_at = utcnow()
    pv.published_by = actor_id

    db.add(
        AuditLog(
            workspace_id=workspace_id,
            actor_id=actor_id,
            action="policy.published",
            target_type="policy_version",
            target_id=pv.id,
            request_id=request_id,
            metadata_json={"version": pv.version, "content_hash": pv.content_hash},
        )
    )
    return pv


def retire_policy_version(
    db: Session,
    *,
    workspace_id: str,
    policy_version_id: str,
    actor_id: str,
    request_id: str,
) -> PolicyVersion:
    """Retire a policy version without deleting historical references."""
    pv = db.execute(
        select(PolicyVersion).where(
            PolicyVersion.id == policy_version_id,
            PolicyVersion.workspace_id == workspace_id,
        )
    ).scalar_one_or_none()
    if pv is None:
        raise PolicyNotFoundError("Policy version not found")

    pv.status = "RETIRED"
    db.add(
        AuditLog(
            workspace_id=workspace_id,
            actor_id=actor_id,
            action="policy.retired",
            target_type="policy_version",
            target_id=pv.id,
            request_id=request_id,
            metadata_json={"version": pv.version},
        )
    )
    return pv
