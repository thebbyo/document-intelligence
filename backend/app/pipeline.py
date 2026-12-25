"""The steps a document goes through. Each step is one job and safe to run twice."""

import logging
import time

from psycopg import Connection
from psycopg.types.json import Jsonb

from . import embed, jobs, storage
from .config import settings
from .db import tx
from .errors import PermanentError
from .extract import llm, register, rules, segment
from .extract.model import Extraction
from .ingest import ocr, pdf, sheet
from .ingest.layout import Page, Word, page_text, words_from_text
from .store import insert_records, load, lock_records, log_event, update_record

log = logging.getLogger(__name__)
EMBED_BATCH = 200


# --- 1. prepare: open the file, count pages, fan out ------------------------


def prepare(job: dict) -> None:
    doc = _document(job)
    path = storage.path_for(doc["sha256"])
    if not path.exists():
        raise PermanentError("The uploaded file is no longer in storage. Upload it again.")
    if doc["kind"] in ("pdf", "image"):
        _fan_out(job, doc, path)
        return
    pages = _text_page(path) if doc["kind"] == "text" else _sheet_pages(path, doc["kind"])
    with tx() as conn:
        _begin(conn, job, len(pages))
        _save_pages(conn, doc["id"], pages)
        for p in pages:
            if p.error:
                log_event(conn, doc["id"], "sheet_warning", f"{p.label}: {p.error}")
        jobs.enqueue(conn, doc["id"], "extract")
        conn.execute(
            "UPDATE documents SET stage = 'extracting', pages_done = %s WHERE id = %s", (len(pages), doc["id"])
        )
        _complete(conn, job)


def _fan_out(job: dict, doc: dict, path) -> None:
    count = pdf.page_count(path) if doc["kind"] == "pdf" else ocr.frame_count(path)
    if count == 0:
        raise PermanentError("The file has no pages.")
    if count > settings().max_pages:
        raise PermanentError(f"The file has {count:,} pages; the limit is {settings().max_pages:,}.")
    size = settings().chunk_pages
    with tx() as conn:
        _begin(conn, job, count)
        for n, start in enumerate(range(1, count + 1, size)):
            jobs.enqueue(conn, doc["id"], "pages", {"from": start, "to": min(start + size - 1, count)}, priority=n)
        _complete(conn, job)


def _begin(conn: Connection, job: dict, page_count: int) -> None:
    conn.execute("DELETE FROM pages WHERE document_id = %s", (job["document_id"],))
    conn.execute(
        "UPDATE documents SET status = 'processing', stage = 'reading', page_count = %s, pages_done = 0, pages_failed = 0, "
        "started_at = coalesce(started_at, now()), error = NULL WHERE id = %s",
        (page_count, job["document_id"]),
    )
    log_event(conn, job["document_id"], "started", f"Reading {page_count} page{'s' if page_count != 1 else ''}")


def _text_page(path) -> list[Page]:
    text = sheet.decode(path.read_bytes()).replace("\r\n", "\n")
    words, width, height = words_from_text(text)
    return [Page(1, "text", width, height, words, text, "Pasted text", 1.0)]


def _sheet_pages(path, kind: str) -> list[Page]:
    pages = []
    for n, s in enumerate(sheet.read_sheets(path, kind), 1):
        width = max(len(r) for r in s.rows)
        rows = [r + [""] * (width - len(r)) for r in s.rows]
        pages.append(
            Page(
                n,
                "sheet",
                width,
                len(rows),
                [],
                register.to_text(rows),
                s.name,
                1.0,
                error="; ".join(s.warnings) or None,
            )
        )
    return pages


# --- 2. pages: text or OCR for a few pages ----------------------------------


def read_pages(job: dict) -> None:
    doc = _document(job)
    first, last = job["payload"]["from"], job["payload"]["to"]
    path = storage.path_for(doc["sha256"])
    reader = _pdf_pages if doc["kind"] == "pdf" else _image_pages
    pages = list(reader(path, doc["sha256"], first, last))
    with tx() as conn:
        _save_pages(conn, doc["id"], pages)
        _pages_progress(conn, doc["id"])
        _complete(conn, job)


def _pdf_pages(path, sha256: str, first: int, last: int):
    with pdf.open_pdf(path) as doc:
        for no in range(first, last + 1):
            start = time.monotonic()
            page = doc[no - 1]
            result = pdf.read_digital(page, no)
            if result is None:
                result, picture = ocr.read_image(pdf.render(page, settings().ocr_dpi), no)
                _save_preview(sha256, no, picture)
            page.close()
            yield _timed(result, start)


def _image_pages(path, sha256: str, first: int, last: int):
    start = time.monotonic()
    for no, frame in enumerate(ocr.frames(path, first - 1, last), first):
        result, picture = ocr.read_image(frame, no)
        _save_preview(sha256, no, picture)
        yield _timed(result, start)
        start = time.monotonic()


def _timed(page: Page, start: float) -> Page:
    page.text = page_text(page)
    page.ms = int((time.monotonic() - start) * 1000)
    return page


def _save_preview(sha256: str, no: int, picture) -> None:
    """The reviewer sees the straightened image, because the boxes were measured on it."""
    target = storage.preview_path(sha256, no)
    target.parent.mkdir(parents=True, exist_ok=True)
    picture.thumbnail((1700, 2400))
    partial = target.with_suffix(".tmp")
    picture.save(partial, "JPEG", quality=82)
    partial.replace(target)


def _save_pages(conn: Connection, document_id, pages: list[Page]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO pages (document_id, page_no, label, method, text, words, width, height, confidence, ms, error)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (document_id, page_no) DO UPDATE SET label = excluded.label, method = excluded.method, text = excluded.text,
                 words = excluded.words, width = excluded.width, height = excluded.height, confidence = excluded.confidence,
                 ms = excluded.ms, error = excluded.error""",
            [
                (
                    document_id,
                    p.no,
                    p.label,
                    p.method,
                    p.text,
                    Jsonb([w.dump() for w in p.words]),
                    p.width,
                    p.height,
                    p.confidence,
                    p.ms,
                    p.error,
                )
                for p in pages
            ],
        )


def _pages_progress(conn: Connection, document_id) -> None:
    """Counts saved pages under a row lock, so exactly one chunk sees itself as the last.

    NO KEY matters: inserting a page already holds a shared key lock on the document through its foreign key.
    Two chunks that both held it and both asked for a full lock would wait for each other forever.
    """
    doc = conn.execute("SELECT * FROM documents WHERE id = %s FOR NO KEY UPDATE", (document_id,)).fetchone()
    seen = conn.execute(
        "SELECT count(*) AS n, count(*) FILTER (WHERE method = 'failed') AS bad FROM pages WHERE document_id = %s",
        (document_id,),
    ).fetchone()
    conn.execute(
        "UPDATE documents SET pages_done = %s, pages_failed = %s WHERE id = %s", (seen["n"], seen["bad"], document_id)
    )
    if seen["n"] < doc["page_count"] or doc["stage"] != "reading":
        return
    if seen["bad"] == doc["page_count"]:
        _fail_document(conn, document_id, "None of the pages could be read.")
        return
    conn.execute("UPDATE documents SET stage = 'extracting' WHERE id = %s", (document_id,))
    jobs.enqueue(conn, document_id, "extract")


# --- 3. extract: pages to records -------------------------------------------


def extract(job: dict) -> None:
    doc = _document(job)
    with tx() as conn:
        pages = [
            _page(r)
            for r in conn.execute(
                "SELECT * FROM pages WHERE document_id = %s AND method <> 'failed' ORDER BY page_no", (doc["id"],)
            )
        ]
    found = extract_document(doc["kind"], pages)
    with tx() as conn:
        ids = insert_records(conn, doc["id"], found)
        log_event(conn, doc["id"], "extracted", f"Found {len(ids)} record{'s' if len(ids) != 1 else ''}")
        for n in range(0, len(ids), EMBED_BATCH):
            jobs.enqueue(conn, doc["id"], "embed", {"from": n + 1, "to": n + EMBED_BATCH}, priority=n // EMBED_BATCH)
        for n, record_id in enumerate(_for_ai(conn, ids)):
            jobs.enqueue(conn, doc["id"], "ai", {"record_id": str(record_id)}, priority=n + 1)
        conn.execute("UPDATE documents SET stage = 'indexing' WHERE id = %s", (doc["id"],))
        _complete(conn, job)


def extract_document(kind: str, pages: list[Page]) -> list[tuple[Extraction, str, str | None]]:
    """(extraction, origin, extra search text) for everything found in the file."""
    if kind not in ("xlsx", "xls", "csv"):
        return [_from_bundle(b) for b in segment.split(pages)]
    out = []
    for page in pages:
        rows = register.to_rows(page.text)
        listed = register.extract_register(page, rows, typed=kind != "csv")
        if listed:
            out += [(x, "register", None) for x in listed]
        else:
            form = register.as_form(page, rows[:2000])
            forms = [_from_bundle(b, "." if kind != "csv" else None) for b in segment.split([form])]
            if forms:
                forms[0][0].unlisted_rows = register.unlisted_rows(rows, sum(len(x.items) for x, *_ in forms))
            out += forms
    # Notes and lookup tabs beside a real invoice are not findings of their own.
    useful = [o for o in out if o[0].kind != "other"]
    return useful or out


def _from_bundle(bundle: segment.Bundle, decimal: str | None = None) -> tuple[Extraction, str, str | None]:
    x = rules.extract(bundle, decimal)
    extra = " ".join(page_text(f.page) for f in bundle.facts)[:2000] if x.kind == "other" else None
    return x, "document", extra


def _for_ai(conn: Connection, ids: list) -> list:
    if settings().ai_provider == "none":
        return []
    unsure = "" if settings().ai_mode == "always" else "AND status = 'needs_review'"
    return [
        r["id"]
        for r in conn.execute(
            f"SELECT id FROM records WHERE id = ANY(%s) AND origin = 'document' {unsure} ORDER BY seq", (ids,)
        )
    ]  # noqa: S608


def _page(r: dict) -> Page:
    return Page(
        r["page_no"],
        r["method"],
        r["width"],
        r["height"],
        [Word(*w) for w in r["words"]],
        r["text"],
        r["label"],
        r["confidence"],
    )


# --- 4. embed and ai: improve records that are already visible ----------------


def embed_records(job: dict) -> None:
    with tx() as conn:
        rows = conn.execute(
            "SELECT id, search_text FROM records WHERE document_id = %s AND seq BETWEEN %s AND %s",
            (job["document_id"], job["payload"]["from"], job["payload"]["to"]),
        ).fetchall()
    vectors = embed.embed([r["search_text"] for r in rows])
    with tx() as conn, conn.cursor() as cur:
        lock_records(conn)
        cur.executemany(
            # Compared by text, not version: an approval in the meantime changes nothing that was embedded.
            "UPDATE records SET embedding = %s WHERE id = %s AND search_text = %s",
            [(v, r["id"], r["search_text"]) for r, v in zip(rows, vectors)],
        )
        _complete(conn, job)


def ask_ai(job: dict) -> None:
    record_id = job["payload"]["record_id"]
    with tx() as conn:
        loaded = load(conn, record_id)
        if loaded is None:
            _complete(conn, job)
            return
        row, before = loaded
        pages = [
            _page(r)
            for r in conn.execute(
                "SELECT * FROM pages WHERE document_id = %s AND page_no BETWEEN %s AND %s AND method <> 'failed' ORDER BY page_no",
                (row["document_id"], row["page_from"], row["page_to"]),
            )
        ]
    for p in pages:
        if p.method == "sheet":
            p.words = register.as_form(p, register.to_rows(p.text)).words
    after = llm.extract(pages, before, _pictures(row["document_id"], pages))
    with tx() as conn:
        lock_records(conn)
        current = conn.execute("SELECT version, status FROM records WHERE id = %s FOR UPDATE", (record_id,)).fetchone()
        # Someone may have corrected the record while the model was thinking. People win.
        if current and current["version"] == row["version"] and current["status"] != "approved":
            update_record(conn, record_id, after)
            log_event(
                conn,
                row["document_id"],
                "ai_checked",
                f"AI checked record {row['seq']}",
                record_id=record_id,
                data={"model": settings().ai_model, "rejected": after.rejected, "usage": after.usage},
            )
            jobs.enqueue(conn, row["document_id"], "embed", {"from": row["seq"], "to": row["seq"]})
        _complete(conn, job)


def _pictures(document_id, pages: list[Page]) -> list[bytes]:
    """The straightened scans, for a model that can see. Digital pages need none: their text is exact."""
    if not settings().ai_vision or settings().ai_provider == "openai":
        return []
    with tx() as conn:
        doc = conn.execute("SELECT sha256 FROM documents WHERE id = %s", (document_id,)).fetchone()
    paths = [storage.preview_path(doc["sha256"], p.no) for p in pages if p.method == "ocr"] if doc else []
    return [p.read_bytes() for p in paths[: settings().ai_max_pictures] if p.exists()]


# --- outcomes ---------------------------------------------------------------

STEPS = {"prepare": prepare, "pages": read_pages, "extract": extract, "embed": embed_records, "ai": ask_ai}


class LeaseLost(Exception):
    """Another worker took over; this transaction must not commit."""


def run(job: dict) -> None:
    try:
        STEPS[job["kind"]](job)
    except LeaseLost:
        log.warning("job %s: lease lost, result discarded", job["id"])
    except Exception as e:
        permanent = isinstance(e, PermanentError)
        if not permanent:
            log.exception("job %s (%s) failed on attempt %s", job["id"], job["kind"], job["attempts"])
        message = (
            str(e)
            if permanent or isinstance(e, llm.ModelUnavailable)
            else f"Unexpected {type(e).__name__} while processing."
        )
        with tx() as conn:
            failed(conn, job, message, permanent)


def failed(conn: Connection, job: dict, message: str, permanent: bool = False) -> None:
    if not permanent and job["attempts"] < settings().job_max_attempts:
        jobs.retry(conn, job, message)
        return
    jobs.give_up(conn, job, message)
    _GAVE_UP[job["kind"]](conn, job, message)
    _settle(conn, job["document_id"])


def _pages_gave_up(conn: Connection, job: dict, message: str) -> None:
    """One bad page must not cost its neighbours: split the chunk and find it."""
    first, last = job["payload"]["from"], job["payload"]["to"]
    if last > first:
        for no in range(first, last + 1):
            jobs.enqueue(conn, job["document_id"], "pages", {"from": no, "to": no}, priority=job["priority"])
        return
    _save_pages(conn, job["document_id"], [Page(first, "failed", error=message)])
    log_event(conn, job["document_id"], "page_failed", f"Page {first} could not be read: {message}")
    _pages_progress(conn, job["document_id"])


def _ai_gave_up(conn: Connection, job: dict, message: str) -> None:
    log_event(
        conn,
        job["document_id"],
        "ai_unavailable",
        f"The AI check was skipped, rule results kept: {message}",
        record_id=job["payload"]["record_id"],
    )


def _fail_document(conn: Connection, document_id, message: str) -> None:
    conn.execute(
        "UPDATE documents SET status = 'failed', stage = 'failed', error = %s, finished_at = now() WHERE id = %s",
        (message, document_id),
    )
    log_event(conn, document_id, "failed", message)


_GAVE_UP = {
    "prepare": lambda conn, job, message: _fail_document(conn, job["document_id"], message),
    "extract": lambda conn, job, message: _fail_document(conn, job["document_id"], message),
    "pages": _pages_gave_up,
    "embed": lambda conn, job, message: log_event(
        conn, job["document_id"], "index_failed", f"Semantic indexing failed: {message}"
    ),
    "ai": _ai_gave_up,
}


def _complete(conn: Connection, job: dict) -> None:
    """Marks the job done in the same transaction as its results, so neither exists without the other."""
    if not jobs.finish(conn, job):
        raise LeaseLost
    _settle(conn, job["document_id"])


def _settle(conn: Connection, document_id) -> None:
    doc = conn.execute("SELECT * FROM documents WHERE id = %s FOR NO KEY UPDATE", (document_id,)).fetchone()
    if doc is None or doc["status"] != "processing" or jobs.active(conn, document_id):
        return
    status = "completed_with_errors" if doc["pages_failed"] else "completed"
    conn.execute(
        "UPDATE documents SET status = %s, stage = 'done', finished_at = now() WHERE id = %s", (status, document_id)
    )
    log_event(
        conn,
        document_id,
        "completed",
        "Processing finished" if status == "completed" else f"Finished with {doc['pages_failed']} unreadable pages",
    )


def _document(job: dict) -> dict:
    with tx() as conn:
        doc = conn.execute("SELECT * FROM documents WHERE id = %s", (job["document_id"],)).fetchone()
    if doc is None:
        raise PermanentError("The document was deleted.")
    return doc
