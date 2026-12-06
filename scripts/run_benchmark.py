"""Run configurable VeriCall benchmark profiles and write measured artifact report."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend.app.benchmarks.runner import execute_benchmark_profile
from backend.app.core.config import get_settings
from backend.app.db.session import get_session_factory


def main() -> None:
    parser = argparse.ArgumentParser(description="Run VeriCall benchmark profile")
    parser.add_argument(
        "--profile",
        default="steady",
        choices=["smoke", "steady", "burst", "volume_100k", "fault"],
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--calls", type=int, default=None)
    parser.add_argument("--output", default=None, help="Optional JSON output path")
    args = parser.parse_args()

    cfg = get_settings()
    SessionLocal = get_session_factory()
    with SessionLocal() as db:
        run = execute_benchmark_profile(
            db,
            workspace_id=cfg.vericall_default_workspace_id,
            profile_name=args.profile,
            seed=args.seed,
            call_count_override=args.calls,
            settings=cfg,
        )
        report = {
            "benchmark_id": run.id,
            "profile_name": run.profile_name,
            "git_sha": run.git_sha,
            "environment": run.environment_json,
            "configuration": run.configuration_json,
            "result": run.result_json,
        }

    print(json.dumps(report, indent=2))
    if args.output:
        Path(args.output).write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
