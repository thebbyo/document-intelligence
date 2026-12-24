"""Supervisor plus worker processes.

PDF and image parsers are native code. A hostile or broken file can hang or crash them in ways
Python cannot catch, so each worker is its own process and the kernel ends it when time is up.
"""

import logging
import multiprocessing as mp
import os
import signal
import socket
import time

from . import jobs
from .config import settings
from .db import close_pool, migrate, tx
from .pipeline import failed, run

log = logging.getLogger("worker")
IDLE_S = 0.3
JOBS_PER_PROCESS = 400


def work(name: str) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
    # Default action: the kernel kills the process even while it is stuck inside a C library.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    for _ in range(JOBS_PER_PROCESS):
        job = None
        while job is None:
            if stopping:
                return
            with tx() as conn:
                job = jobs.claim(conn, name)
            if job is None:
                time.sleep(IDLE_S)
        signal.alarm(settings().job_timeout_s)
        try:
            run(job)
        finally:
            signal.alarm(0)


def recover(worker: str | None = None, reason: str = "The worker stopped responding.") -> int:
    """Returns the jobs of dead workers to the queue. It must never bring the supervisor down with it."""
    try:
        with tx() as conn:
            lost = jobs.abandoned(conn, worker)
            for job in lost:
                failed(conn, job, reason)
        return len(lost)
    except Exception:
        log.exception("could not return the jobs of %s; their lease will expire", worker or "expired workers")
        return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    migrate()
    close_pool()  # connections must not be shared across fork
    ctx = mp.get_context("spawn")
    stopping = []
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopping.append(True))
    host, serial = socket.gethostname(), 0
    crew: dict[str, mp.Process] = {}
    # A container restarts with the same host name and process id, so what its former self left running is known.
    recover(f"{host}-{os.getpid()}-", "The worker was restarted.")
    log.info("starting %d worker processes", settings().worker_processes)
    checked = 0.0
    while not stopping:
        for name, proc in list(crew.items()):
            if proc.is_alive():
                continue
            del crew[name]
            if proc.exitcode:
                why = (
                    "Processing took too long and was stopped."
                    if proc.exitcode == -signal.SIGALRM
                    else "Processing crashed."
                )
                log.warning("%s ended with %s, %d job(s) returned", name, proc.exitcode, recover(name, why))
        while len(crew) < settings().worker_processes:
            serial += 1
            name = f"{host}-{os.getpid()}-{serial}"
            crew[name] = ctx.Process(target=work, args=(name,), name=name)
            crew[name].start()
        if time.monotonic() - checked > 10:
            checked = time.monotonic()
            recover()
        time.sleep(0.5)
    for proc in crew.values():
        proc.terminate()
    deadline = time.monotonic() + 20
    for name, proc in crew.items():
        proc.join(max(deadline - time.monotonic(), 0))
        if proc.is_alive():
            proc.kill()
            proc.join()
            recover(name, "The worker was shut down.")


if __name__ == "__main__":
    main()
