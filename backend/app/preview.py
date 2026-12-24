"""Pictures of digital PDF pages, drawn on request in a process of their own.

PDFium allows one thread at a time and can crash on a hostile file. Neither may reach the API, which has many
threads and serves everyone.
"""

import io
import signal
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from pathlib import Path

from .ingest import pdf

SECONDS = 20
_lock = threading.Lock()
_pool: ProcessPoolExecutor | None = None


class CannotDraw(Exception):
    pass


def draw(path: Path, page_no: int) -> bytes:
    for _ in range(2):  # a neighbour's bad page can take this one down with it, so it gets a second try
        pool = _current()
        try:
            return pool.submit(_draw, path, page_no).result()
        except BrokenProcessPool:
            close(pool)
        except RuntimeError:  # PDFium refused the page, or the pool was replaced a moment ago
            continue
    raise CannotDraw


def _draw(path: Path, page_no: int) -> bytes:
    signal.alarm(SECONDS)  # the kernel ends this process if PDFium never returns
    try:
        out = io.BytesIO()
        with pdf.open_pdf(path) as book:
            pdf.render(book[page_no - 1], 130, 1800).save(out, "JPEG", quality=85)
        return out.getvalue()
    finally:
        signal.alarm(0)


def _current() -> ProcessPoolExecutor:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ProcessPoolExecutor(2, mp_context=get_context("spawn"))
        return _pool


def close(pool: ProcessPoolExecutor | None = None) -> None:
    """Drops the given pool, unless another request has already replaced it."""
    global _pool
    with _lock:
        if _pool is not None and pool in (None, _pool):
            _pool.shutdown(wait=False)
            _pool = None
