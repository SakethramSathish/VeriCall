"""Entrypoint for the VeriCall Outbox Dispatcher service."""

import os

from backend.app.workers.dispatcher import run_dispatcher_loop

if __name__ == "__main__":
    dispatcher_id = os.environ.get("HOSTNAME", "dispatcher-1")
    run_dispatcher_loop(dispatcher_id=dispatcher_id)
