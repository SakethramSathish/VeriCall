"""Entrypoint for the VeriCall Verification Worker service."""

import os

from backend.app.workers.worker import run_worker_loop

if __name__ == "__main__":
    wid = f"worker-{os.environ.get('HOSTNAME', '1')}"
    run_worker_loop(worker_id=wid)
