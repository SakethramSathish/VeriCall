"""One-command smoke verification script executed by `make run`."""

from __future__ import annotations

import argparse
import sys
import time

import httpx


def wait_for_ready(api_url: str, timeout_s: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{api_url}/health/ready", timeout=3.0)
            if resp.status_code == 200:
                data = resp.json()["data"]
                if data.get("ready"):
                    return data
        except Exception:
            pass
        time.sleep(1.5)
    raise RuntimeError(f"API at {api_url} did not become ready within {timeout_s}s")


def run_smoke_demo(api_url: str, web_url: str) -> int:
    print(f"[VeriCall] Waiting for API readiness at {api_url}/health/ready ...")
    ready_info = wait_for_ready(api_url)
    print(
        f"[VeriCall] Stack ready (postgres={ready_info['postgres']['ok']}, "
        f"redis={ready_info['redis']['ok']}, llm={ready_info['llm_provider']['status']})"
    )

    # 1. Trigger synthetic sample simulation pack (40 calls across all mandatory invariants)
    sim_resp = httpx.post(
        f"{api_url}/simulations",
        json={"call_count": 40, "events_per_call": 8, "seed": 2026, "process_immediately": True},
        timeout=15.0,
    )
    sim_resp.raise_for_status()
    sim_id = sim_resp.json()["data"]["simulation_id"]
    print(f"[VeriCall] Queued sample scenario simulation {sim_id}; waiting for completion...")

    for _ in range(60):
        st_resp = httpx.get(f"{api_url}/simulations/{sim_id}", timeout=5.0)
        st_resp.raise_for_status()
        sim_data = st_resp.json()["data"]
        if sim_data["status"] == "completed":
            print(
                f"[VeriCall] Simulation completed: {sim_data['generated_calls']} calls, "
                f"{sim_data['generated_events']} events."
            )
            break
        if sim_data["status"] == "failed":
            raise RuntimeError(f"Simulation failed: {sim_data.get('error_message')}")
        time.sleep(0.5)

    # 2. Run smoke benchmark (500 calls via API)
    bench_resp = httpx.post(
        f"{api_url}/benchmarks",
        json={"profile": "smoke", "seed": 42, "call_count_override": 500},
        timeout=60.0,
    )
    bench_resp.raise_for_status()
    bench_data = bench_resp.json()["data"]
    if "result" not in bench_data or not bench_data["result"]:
        bid = bench_data["benchmark_id"]
        for _ in range(60):
            b_get = httpx.get(f"{api_url}/benchmarks/{bid}", timeout=5.0).json()["data"]
            if b_get["status"] == "completed":
                bench_data = b_get
                break
            time.sleep(0.5)

    # 3. Fetch real dashboard overview statistics
    ov = httpx.get(f"{api_url}/dashboard/overview", timeout=10.0).json()["data"]
    kpis = ov["kpis"]
    bench_res = bench_data.get("result") or {}

    print("\n================ VERICALL SMOKE DEMO SUMMARY ================")
    print(f"Total Calls Received   : {kpis['total_calls_received']}")
    print(f"Total Calls Verified   : {kpis['total_calls_verified']}")
    print(f"Open Findings          : {kpis['open_findings']} (critical={kpis['critical_findings']}, high={kpis['high_findings']})")
    print(f"Inconclusive Calls     : {kpis['inconclusive_calls']}")
    print(f"Violation Rate         : {kpis['violation_rate_pct']}%")
    print(f"Total Events Ingested  : {kpis['total_events_ingested']}")
    if bench_res:
        print(
            f"Smoke Benchmark        : {bench_res.get('events_processed')} events in "
            f"{bench_res.get('wall_time_seconds')}s -> {bench_res.get('throughput_events_per_sec')} events/sec "
            f"(eval P95={bench_res.get('eval_latency_ms', {}).get('p95')} ms)"
        )
    print(f"Dashboard URL          : {web_url}")
    print(f"API Swagger Docs       : {api_url.replace('/api/v1', '')}/docs")
    print("=============================================================\n")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--api-url", default="http://localhost:8000/api/v1")
    parser.add_argument("--web-url", default="http://localhost:5173")
    args = parser.parse_args()
    sys.exit(run_smoke_demo(args.api_url, args.web_url))
