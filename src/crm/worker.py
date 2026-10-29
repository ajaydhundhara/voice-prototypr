"""The CRM's background worker. Run it with `python -m crm.worker` (or `scripts/run-crm-worker`).

It leases due jobs and runs each inside its own workspace (platform/jobs.py). It wakes on the
`crm_jobs` notification that every new job sends, and otherwise checks every
`CRM_WORKER_POLL_S` seconds.
"""

import asyncio
import contextlib
import logging
import os
import signal
import socket
import sys

import psycopg

from .clock import Clock, SystemClock
from .db import create_engine, libpq_url, sessionmaker
from .platform.jobs import JOBS_CHANNEL, run_pending
from .settings import Settings, SettingsError

log = logging.getLogger("crm.worker")


async def _wake_on_notify(conninfo: str, wake: asyncio.Event) -> None:
    while True:
        try:
            async with await psycopg.AsyncConnection.connect(conninfo, autocommit=True) as conn:
                await conn.execute(f"LISTEN {JOBS_CHANNEL}")
                async for _ in conn.notifies():
                    wake.set()
        except (OSError, psycopg.Error):
            await asyncio.sleep(1)


async def serve(settings: Settings, stop: asyncio.Event, clock: Clock | None = None) -> None:
    clock = clock or SystemClock()
    engine = create_engine(settings)
    sessions = sessionmaker(engine)
    worker_id = f"{socket.gethostname()}:{os.getpid()}"
    wake = asyncio.Event()
    listener = asyncio.create_task(_wake_on_notify(libpq_url(settings.database_url), wake))
    log.info("worker %s started", worker_id)
    try:
        while not stop.is_set():
            try:
                ran = await run_pending(sessions, clock, worker_id, lease_s=settings.worker_lease_s)
            except Exception:
                log.exception("could not lease jobs; retrying")
                ran = 0
            if ran:
                continue
            wake.clear()
            waiters = [asyncio.create_task(wake.wait()), asyncio.create_task(stop.wait())]
            await asyncio.wait(
                waiters, timeout=settings.worker_poll_s, return_when=asyncio.FIRST_COMPLETED
            )
            for waiter in waiters:
                waiter.cancel()
    finally:
        listener.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listener
        await engine.dispose()


def main() -> None:
    try:
        settings = Settings().require()
    except SettingsError as error:
        sys.exit(str(error))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    async def run() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        await serve(settings, stop)

    asyncio.run(run())


if __name__ == "__main__":
    main()
