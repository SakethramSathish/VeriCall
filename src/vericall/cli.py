"""VeriCall command-line interface."""

from __future__ import annotations

import argparse
import json
import sys

from backend.app.benchmarks.runner import execute_benchmark_profile
from backend.app.core.config import get_settings
from backend.app.db.session import get_session_factory
from backend.app.policies.service import ensure_default_published_policy
from backend.app.simulator.generator import run_adversarial_lab_suite


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vericall", description="VeriCall CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    adv_p = sub.add_parser("adversarial", help="Run adversarial invariant suite")
    adv_p.add_argument("--seed", type=int, default=42)

    bench_p = sub.add_parser("benchmark", help="Run a workload benchmark profile")
    bench_p.add_argument("--profile", default="smoke")
    bench_p.add_argument("--seed", type=int, default=42)
    bench_p.add_argument("--calls", type=int, default=None)

    args = parser.parse_args(argv)
    cfg = get_settings()
    SessionLocal = get_session_factory()

    if args.command == "adversarial":
        with SessionLocal() as db:
            pv = ensure_default_published_policy(db, cfg.vericall_default_workspace_id)
            db.commit()
            from backend.app.policies.schema import PolicyDocument

            report = run_adversarial_lab_suite(
                workspace_id=cfg.vericall_default_workspace_id,
                policy_doc=PolicyDocument.model_validate(pv.rules_json),
                seed=args.seed,
            )
            print(json.dumps(report, indent=2))
            return 0 if report["regression_status"] == "PASS" else 1

    if args.command == "benchmark":
        with SessionLocal() as db:
            run = execute_benchmark_profile(
                db,
                workspace_id=cfg.vericall_default_workspace_id,
                profile_name=args.profile,
                seed=args.seed,
                call_count_override=args.calls,
                settings=cfg,
            )
            print(json.dumps(run.result_json, indent=2))
            return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
