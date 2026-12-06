"""Per-call event ordering, gap/collision detection, and call lifecycle state machine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from backend.app.domain.events import ALLOWLISTED_EVENT_TYPES


@dataclass
class OrderedEvent:
    db_id: str
    event_id: str
    sequence_no: int
    event_time: datetime
    ingested_at: datetime
    event_type: str
    actor: str
    payload: dict[str, Any]
    source: dict[str, Any]
    is_sequence_collision: bool = False
    is_out_of_order: bool = False
    processing_status: str = "QUEUED"


@dataclass
class SequenceAnomaly:
    anomaly_type: str  # sequence_gap | sequence_collision | timestamp_inversion | unsupported_event
    sequence_no: int | None
    event_id: str | None
    details: str
    missing_sequences: list[int] = field(default_factory=list)


@dataclass
class ReconstructedTimeline:
    ordered_events: list[OrderedEvent]
    anomalies: list[SequenceAnomaly]
    missing_sequences: list[int]
    collision_sequences: set[int]
    unsupported_event_ids: list[str]
    earliest_gap_seq: int | None
    lifecycle_status: str  # OPEN | FINALIZING | CLOSED | INCOMPLETE
    has_uncertainty: bool

    def has_prior_uncertainty(self, sequence_no: int) -> tuple[bool, str | None]:
        """Return (True, reason) if sequence gaps/collisions/unsupported events precede sequence_no."""
        prior_missing = [s for s in self.missing_sequences if s < sequence_no]
        if prior_missing:
            return (
                True,
                f"Missing sequence numbers {prior_missing} before sequence {sequence_no}; "
                "prior state is uncertain.",
            )
        prior_collisions = sorted(s for s in self.collision_sequences if s <= sequence_no)
        if prior_collisions:
            return (
                True,
                f"Sequence collision at sequence numbers {prior_collisions} makes causal order uncertain.",
            )
        prior_unsupported = [
            ev.event_id
            for ev in self.ordered_events
            if ev.sequence_no <= sequence_no and ev.event_type not in ALLOWLISTED_EVENT_TYPES
        ]
        if prior_unsupported:
            return (
                True,
                f"Unsupported event(s) {prior_unsupported} precede/occur at sequence {sequence_no}.",
            )
        return False, None


def reconstruct_timeline(
    events: list[OrderedEvent],
    *,
    within_grace_window: bool = False,
) -> ReconstructedTimeline:
    """Reconstruct an ordered per-call timeline using sequence_no as primary ordering key."""
    if not events:
        return ReconstructedTimeline(
            ordered_events=[],
            anomalies=[],
            missing_sequences=[],
            collision_sequences=set(),
            unsupported_event_ids=[],
            earliest_gap_seq=None,
            lifecycle_status="OPEN",
            has_uncertainty=False,
        )

    # Sort primarily by sequence_no, tie-break by event_time and event_id for deterministic stability
    sorted_events = sorted(events, key=lambda e: (e.sequence_no, e.event_time, e.event_id))

    anomalies: list[SequenceAnomaly] = []
    seen_sequences: dict[int, list[OrderedEvent]] = {}
    unsupported_event_ids: list[str] = []

    for ev in sorted_events:
        seen_sequences.setdefault(ev.sequence_no, []).append(ev)
        if ev.event_type not in ALLOWLISTED_EVENT_TYPES:
            unsupported_event_ids.append(ev.event_id)
            anomalies.append(
                SequenceAnomaly(
                    anomaly_type="unsupported_event",
                    sequence_no=ev.sequence_no,
                    event_id=ev.event_id,
                    details=f"Unsupported event_type '{ev.event_type}' at seq {ev.sequence_no}",
                )
            )

    collision_sequences: set[int] = set()
    for seq, group in sorted(seen_sequences.items()):
        if len(group) > 1 or any(g.is_sequence_collision for g in group):
            collision_sequences.add(seq)
            anomalies.append(
                SequenceAnomaly(
                    anomaly_type="sequence_collision",
                    sequence_no=seq,
                    event_id=",".join(g.event_id for g in group),
                    details=f"Multiple distinct events share sequence_no {seq}",
                )
            )

    # Detect gaps starting from 1 (or 0 if 0 is present)
    min_seq = min(seen_sequences.keys())
    expected_start = 0 if min_seq == 0 else 1
    max_seq = max(seen_sequences.keys())
    missing_sequences = [s for s in range(expected_start, max_seq + 1) if s not in seen_sequences]

    if missing_sequences:
        anomalies.append(
            SequenceAnomaly(
                anomaly_type="sequence_gap",
                sequence_no=missing_sequences[0],
                event_id=None,
                details=f"Missing sequence numbers: {missing_sequences}",
                missing_sequences=missing_sequences,
            )
        )

    # Check event_time consistency against sequence_no
    prev_ev: OrderedEvent | None = None
    for ev in sorted_events:
        if prev_ev is not None and ev.sequence_no > prev_ev.sequence_no:
            if ev.event_time < prev_ev.event_time:
                anomalies.append(
                    SequenceAnomaly(
                        anomaly_type="timestamp_inversion",
                        sequence_no=ev.sequence_no,
                        event_id=ev.event_id,
                        details=(
                            f"event_time {ev.event_time.isoformat()} at seq {ev.sequence_no} "
                            f"precedes seq {prev_ev.sequence_no} time {prev_ev.event_time.isoformat()}"
                        ),
                    )
                )
        prev_ev = ev

    has_call_ended = any(ev.event_type == "call_ended" for ev in sorted_events)
    has_system_error = any(
        ev.event_type == "system_error" and not bool(ev.payload.get("retryable", False))
        for ev in sorted_events
    )
    has_uncertainty = bool(missing_sequences or collision_sequences or unsupported_event_ids)

    if has_uncertainty and not within_grace_window:
        lifecycle_status = "INCOMPLETE"
    elif has_system_error:
        lifecycle_status = "INCOMPLETE"
    elif has_call_ended and within_grace_window:
        lifecycle_status = "FINALIZING"
    elif has_call_ended:
        lifecycle_status = "CLOSED"
    else:
        lifecycle_status = "OPEN"

    return ReconstructedTimeline(
        ordered_events=sorted_events,
        anomalies=anomalies,
        missing_sequences=missing_sequences,
        collision_sequences=collision_sequences,
        unsupported_event_ids=unsupported_event_ids,
        earliest_gap_seq=missing_sequences[0] if missing_sequences else None,
        lifecycle_status=lifecycle_status,
        has_uncertainty=has_uncertainty,
    )
