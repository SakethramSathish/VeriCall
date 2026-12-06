"""Prometheus-compatible observability metrics for VeriCall."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram, generate_latest

events_received_total = Counter(
    "vericall_events_received_total",
    "Total structured events received by ingestion API",
    ["workspace_id", "event_type", "status"],
)

events_processed_total = Counter(
    "vericall_events_processed_total",
    "Total events processed by verification workers",
    ["workspace_id", "outcome"],
)

findings_total = Counter(
    "vericall_findings_total",
    "Total findings created by rule, severity, and source type",
    ["workspace_id", "rule_id", "severity", "source_type"],
)

duplicate_events_total = Counter(
    "vericall_duplicate_events_total",
    "Total duplicate event_id deliveries detected idempotently",
    ["workspace_id"],
)

queue_lag_seconds = Gauge(
    "vericall_queue_lag_seconds",
    "Observed queue lag from event acceptance to worker processing",
    ["workspace_id"],
)

evaluator_latency_seconds = Histogram(
    "vericall_evaluator_latency_seconds",
    "Latency of deterministic and semantic evaluators in seconds",
    ["evaluator_type"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

worker_failures_total = Counter(
    "vericall_worker_failures_total",
    "Total worker processing failures and retries",
    ["component", "error_type"],
)


def render_prometheus_metrics() -> bytes:
    """Render Prometheus exposition format."""
    return generate_latest()
