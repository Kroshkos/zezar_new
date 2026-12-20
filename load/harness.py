"""LD-08 test-only process: run scheduler in the same process as HTTP server.
No public test API; trigger comes from Locust spawn-complete signal on isolated volume."""

import asyncio
import json
import os
from pathlib import Path
from time import monotonic

import uvicorn
from sqlalchemy import func, select

from app.db import engine
from app.main import app
from app.scheduler import run_due
from app.schema_005 import item

assert os.getenv("LOAD_FIXTURE") == "yes" and os.getenv("LOAD_SCHEDULER") == "yes"
root = Path(os.environ["DATA_DIR"])
assert root.name.startswith("load-data.")
assert os.getenv("KANBAN_WORKER") == "false"


async def bench():
    while not (root / "scheduler.start").exists():
        await asyncio.sleep(0.05)
    start = monotonic()
    report = {}
    try:
        report["processed"] = await asyncio.to_thread(run_due)
        report["elapsed_seconds"] = round(monotonic() - start, 3)
        with engine.connect() as db:
            report["reporting_overdue"] = db.scalar(
                select(func.count())
                .select_from(item)
                .where(item.c.kanban_stage == "reporting", item.c.overdue.is_(True))
            )
        report["error"] = None
    except Exception as exc:
        report["error"] = str(exc)
        report["elapsed_seconds"] = round(monotonic() - start, 3)
    (root / "scheduler-result.json").write_text(json.dumps(report, indent=2))
    print("LD-08:", report, flush=True)


async def main():
    job = asyncio.create_task(bench())
    try:
        server = uvicorn.Server(
            uvicorn.Config(
                app,
                host="127.0.0.1",
                port=9443,
                ssl_keyfile=str(root / "key.pem"),
                ssl_certfile=str(root / "cert.pem"),
                log_level="warning",
                access_log=False,
            )
        )
        await server.serve()
    finally:
        job.cancel()


asyncio.run(main())
