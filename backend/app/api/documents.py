import io
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from psycopg.errors import DeadlockDetected

from .. import jobs, preview, storage
from ..config import settings
from ..db import tx
from ..errors import PermanentError, UnsupportedFile
from ..ingest.sniff import sniff
from ..security import actor
from ..store import delete_document, lock_records, log_event, mark_copy
from .schemas import DocumentPatch, PasteIn, ReprocessIn

router = APIRouter(prefix="/api/documents", tags=["documents"])
Actor = Annotated[str, Depends(actor)]

LIST = """
SELECT d.*, count(r.id) AS records, count(r.id) FILTER (WHERE r.status = 'needs_review') AS needs_review,
       extract(epoch FROM coalesce(d.finished_at, now()) - d.started_at)::float8 AS seconds
FROM documents d LEFT JOIN records r ON r.document_id = d.id
"""


def find(conn, document_id: UUID) -> dict:
    doc = conn.execute(f"{LIST} WHERE d.id = %s GROUP BY d.id", (document_id,)).fetchone()  # noqa: S608
    if doc is None:
        raise HTTPException(404, "Document not found.")
    return doc


@router.post("", status_code=202)
def upload(who: Actor, files: Annotated[list[UploadFile], File()], is_copy: Annotated[bool, Form()] = False) -> dict:
    """Accepts many files. Each gets its own outcome, so one bad file never blocks the rest."""
    if len(files) > settings().max_files_per_upload:
        raise HTTPException(413, f"Upload at most {settings().max_files_per_upload} files at a time.")
    return {"results": [_accept(f.file, f.filename or "file", who, is_copy) for f in files]}


@router.post("/text", status_code=202)
def paste(who: Actor, body: PasteIn) -> dict:
    result = _accept(io.BytesIO(body.text.encode()), f"{body.name}.txt", who)
    return {"results": [result]}


def _accept(stream, filename: str, who: str, is_copy: bool = False) -> dict:
    name = _clean_name(filename)
    try:
        sha, size, path = storage.save(stream, settings().max_file_mb * 1024 * 1024)
    except storage.TooLarge:
        return {
            "filename": name,
            "status": "rejected",
            "error": f"The file is larger than {settings().max_file_mb} MB.",
        }
    with tx() as conn:
        known = conn.execute("SELECT id FROM documents WHERE sha256 = %s", (sha,)).fetchone()
        if known:
            return {"filename": name, "status": "already_uploaded", "id": known["id"]}
        try:
            kind = sniff(path, name)
        except UnsupportedFile as e:
            path.unlink(missing_ok=True)
            return {"filename": name, "status": "rejected", "error": str(e)}
        row = conn.execute(
            "INSERT INTO documents (sha256, filename, kind, size_bytes, is_copy) VALUES (%s,%s,%s,%s,%s) "
            "ON CONFLICT (sha256) DO NOTHING RETURNING id",
            (sha, name, kind, size, is_copy),
        ).fetchone()
        if row is None:  # the same file arrived twice at the same moment
            known = conn.execute("SELECT id FROM documents WHERE sha256 = %s", (sha,)).fetchone()
            return {"filename": name, "status": "already_uploaded", "id": known["id"]}
        jobs.enqueue(conn, row["id"], "prepare")
        log_event(conn, row["id"], "uploaded", f"Uploaded {name}", actor=who)
        return {"filename": name, "status": "queued", "id": row["id"]}


def _clean_name(filename: str) -> str:
    name = Path(filename.replace("\\", "/")).name
    return "".join(c for c in name if c.isprintable())[:200] or "file"


@router.get("")
def list_documents(
    who: Actor,
    status: Literal["queued", "processing", "completed", "completed_with_errors", "failed"] | None = None,
    kind: Literal["pdf", "image", "xlsx", "xls", "csv", "text"] | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    where = (
        "WHERE (%(status)s::text IS NULL OR d.status = %(status)s) AND (%(kind)s::text IS NULL OR d.kind = %(kind)s) "
        "AND (%(q)s::text IS NULL OR d.filename ILIKE '%%' || %(q)s || '%%')"
    )
    args = {"status": status, "kind": kind, "q": q, "limit": limit, "offset": offset}
    with tx() as conn:
        rows = conn.execute(
            f"{LIST} {where} GROUP BY d.id ORDER BY d.created_at DESC, d.id LIMIT %(limit)s OFFSET %(offset)s", args
        ).fetchall()  # noqa: S608
        total = conn.execute(f"SELECT count(*) AS n FROM documents d {where}", args).fetchone()["n"]  # noqa: S608
    return {"documents": rows, "total": total}


@router.get("/{document_id}")
def get_document(who: Actor, document_id: UUID) -> dict:
    with tx() as conn:
        doc = find(conn, document_id)
        doc["pages"] = conn.execute(
            "SELECT page_no, label, method, confidence, ms, error, length(text) AS characters FROM pages "
            "WHERE document_id = %s ORDER BY page_no",
            (document_id,),
        ).fetchall()
        doc["jobs"] = {
            r["status"]: r["n"]
            for r in conn.execute(
                "SELECT status, count(*) AS n FROM jobs WHERE document_id = %s GROUP BY status", (document_id,)
            )
        }
    return doc


@router.patch("/{document_id}")
def change_document(who: Actor, document_id: UUID, body: DocumentPatch) -> dict:
    """Marks a file as a comparison copy, or as a normal file again, and re-runs the duplicate checks it affects."""
    with tx() as conn:
        if find(conn, document_id)["is_copy"] != body.is_copy:
            mark_copy(conn, document_id, body.is_copy)
            log_event(
                conn,
                document_id,
                "marked",
                "Marked as a comparison copy" if body.is_copy else "Marked as a normal file",
                actor=who,
            )
        return find(conn, document_id)


@router.get("/{document_id}/events")
def events(who: Actor, document_id: UUID) -> dict:
    with tx() as conn:
        find(conn, document_id)
        rows = conn.execute(
            "SELECT * FROM events WHERE document_id = %s ORDER BY id DESC LIMIT 500", (document_id,)
        ).fetchall()
    return {"events": rows}


@router.get("/{document_id}/pages/{page_no}")
def page(who: Actor, document_id: UUID, page_no: int) -> dict:
    with tx() as conn:
        row = conn.execute(
            "SELECT page_no, label, method, text, width, height, confidence, error FROM pages "
            "WHERE document_id = %s AND page_no = %s",
            (document_id, page_no),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Page not found.")
    if len(row["text"]) > 400_000:
        row["text"] = row["text"][:400_000]
        row["shortened"] = True
    return row


@router.get("/{document_id}/pages/{page_no}/image")
def page_image(who: Actor, document_id: UUID, page_no: int):
    with tx() as conn:
        doc = find(conn, document_id)
    if doc["kind"] not in ("pdf", "image") or not 1 <= page_no <= doc["page_count"]:
        raise HTTPException(404, "This page has no picture.")
    cached = storage.preview_path(doc["sha256"], page_no)
    headers = {"Cache-Control": "private, max-age=3600"}
    if cached.exists():
        return FileResponse(cached, media_type="image/jpeg", headers=headers)
    if doc["kind"] != "pdf":
        raise HTTPException(404, "The picture is not ready yet.")
    try:
        picture = preview.draw(storage.path_for(doc["sha256"]), page_no)
    except (preview.CannotDraw, PermanentError):
        raise HTTPException(422, "This page cannot be drawn.") from None
    return Response(picture, media_type="image/jpeg", headers=headers)


@router.get("/{document_id}/file")
def original(who: Actor, document_id: UUID):
    with tx() as conn:
        doc = find(conn, document_id)
    # Always a download, never rendered: an uploaded file must not run in this site's origin.
    return FileResponse(
        storage.path_for(doc["sha256"]), media_type="application/octet-stream", filename=doc["filename"]
    )


def _patiently(work):
    """Runs one transaction, again if it met a worker that was saving results of this very file."""
    for _ in range(3):
        try:
            with tx() as conn:
                return work(conn)
        except DeadlockDetected:
            continue
    raise HTTPException(409, "This document is busy. Try again in a moment.")


@router.post("/{document_id}/reprocess", status_code=202)
def reprocess(who: Actor, document_id: UUID, body: ReprocessIn | None = None) -> dict:
    def work(conn):
        lock_records(conn)  # a correction in progress is either counted below or refused afterwards
        doc = conn.execute("SELECT * FROM documents WHERE id = %s FOR NO KEY UPDATE", (document_id,)).fetchone()
        if doc is None:
            raise HTTPException(404, "Document not found.")
        if doc["status"] in ("queued", "processing"):
            raise HTTPException(409, "This document is still being processed.")
        edited = conn.execute(
            "SELECT count(*) AS n FROM records r WHERE document_id = %s AND (status = 'approved' OR EXISTS "
            "(SELECT 1 FROM events e WHERE e.record_id = r.id AND e.type = 'corrected'))",
            (document_id,),
        ).fetchone()["n"]
        if edited and not (body and body.discard_corrections):
            raise HTTPException(
                409, f"{edited} records were corrected or approved by hand. Reprocessing would discard that work."
            )
        conn.execute("DELETE FROM jobs WHERE document_id = %s", (document_id,))
        conn.execute(
            "UPDATE documents SET status = 'queued', stage = 'queued', error = NULL, started_at = NULL, finished_at = NULL, "
            "pages_done = 0, pages_failed = 0 WHERE id = %s",
            (document_id,),
        )
        jobs.enqueue(conn, document_id, "prepare")
        log_event(conn, document_id, "reprocess", "Processing was started again", actor=who)

    _patiently(work)
    return {"id": document_id, "status": "queued"}


@router.delete("/{document_id}", status_code=204)
def delete(who: Actor, document_id: UUID) -> None:
    sha256 = _patiently(lambda conn: delete_document(conn, document_id))
    if sha256 is None:
        raise HTTPException(404, "Document not found.")
    storage.delete(sha256)
