import csv
import io
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from .. import jobs
from ..db import tx
from ..embed import embed_query
from ..extract.model import FIELDS, Evidence, Item
from ..security import actor
from ..store import load, lock_records, log_event, plain, update_record
from .schemas import ApproveIn, RecordPatch

router = APIRouter(prefix="/api", tags=["records"])
Actor = Annotated[str, Depends(actor)]

SUMMARY = """r.id, r.document_id, r.seq, r.origin, r.kind, r.page_from, r.page_to, r.invoice_number, r.invoice_date, r.supplier_name,
 r.customer_name, r.subtotal, r.tax, r.discount, r.shipping, r.total, r.currency, r.status, r.extractor, r.version, d.filename, d.kind AS file_kind,
 (SELECT count(*) FROM issues i WHERE i.record_id = r.id AND i.severity = 'error') AS errors,
 (SELECT count(*) FROM issues i WHERE i.record_id = r.id AND i.severity = 'warning') AS warnings"""


class Filters:
    """The same filters for listing, search and export."""

    def __init__(
        self,
        document_id: UUID | None = None,
        status: Literal["valid", "needs_review", "approved"] | None = None,
        kind: Literal["invoice", "receipt", "credit_note", "other"] | None = None,
        issue: Annotated[str | None, Query(max_length=40)] = None,
        supplier: Annotated[str | None, Query(max_length=200)] = None,
        customer: Annotated[str | None, Query(max_length=200)] = None,
        invoice_number: Annotated[str | None, Query(max_length=100)] = None,
        currency: Annotated[str | None, Query(pattern="^[A-Za-z]{3}$")] = None,
        date_from: date | None = None,
        date_to: date | None = None,
        min_total: Decimal | None = None,
        max_total: Decimal | None = None,
    ):
        self.args = {k: v for k, v in locals().items() if k not in ("self",) and v is not None}
        if "currency" in self.args:
            self.args["currency"] = currency.upper()

    _SQL = {
        "document_id": "r.document_id = %(document_id)s",
        "status": "r.status = %(status)s",
        "kind": "r.kind = %(kind)s",
        "issue": "EXISTS (SELECT 1 FROM issues i WHERE i.record_id = r.id AND i.code = %(issue)s)",
        "supplier": "r.supplier_name ILIKE '%%' || %(supplier)s || '%%'",
        "customer": "r.customer_name ILIKE '%%' || %(customer)s || '%%'",
        "invoice_number": "r.invoice_number ILIKE '%%' || %(invoice_number)s || '%%'",
        "currency": "r.currency = %(currency)s",
        "date_from": "r.invoice_date >= %(date_from)s",
        "date_to": "r.invoice_date <= %(date_to)s",
        "min_total": "r.total >= %(min_total)s",
        "max_total": "r.total <= %(max_total)s",
    }

    @property
    def where(self) -> str:
        return " AND ".join(self._SQL[k] for k in self.args) or "true"


@router.get("/records")
def list_records(
    who: Actor,
    f: Annotated[Filters, Depends()],
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    args = {**f.args, "limit": limit, "offset": offset}
    order = "r.seq" if "document_id" in f.args else "r.ord DESC"
    with tx() as conn:
        rows = conn.execute(
            f"SELECT {SUMMARY} FROM records r JOIN documents d ON d.id = r.document_id WHERE {f.where} "  # noqa: S608
            f"ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s",
            args,
        ).fetchall()
        total = conn.execute(f"SELECT count(*) AS n FROM records r WHERE {f.where}", args).fetchone()["n"]  # noqa: S608
    return {"records": rows, "total": total}


# Reciprocal rank fusion: each list votes by position, so their unlike scores never need to be compared.
_SEARCH = """
WITH q AS (SELECT websearch_to_tsquery('simple', %(q)s) AS ts),
word AS (
    SELECT r.id, row_number() OVER (ORDER BY ts_rank(r.tsv, q.ts) DESC, similarity(r.search_text, %(q)s) DESC, r.ord DESC) AS n
    FROM records r, q WHERE %(words)s AND (r.tsv @@ q.ts OR r.search_text ILIKE '%%' || %(like)s || '%%') AND {where} LIMIT 200),
page AS (
    SELECT r.id, row_number() OVER (ORDER BY max(ts_rank(p.tsv, q.ts)) DESC) AS n
    FROM pages p JOIN records r ON r.document_id = p.document_id AND p.page_no BETWEEN r.page_from AND r.page_to AND r.origin = 'document', q
    WHERE %(words)s AND p.tsv @@ q.ts AND {where} GROUP BY r.id LIMIT 200),
near AS (
    SELECT id, n FROM (SELECT r.id, r.embedding <=> %(vector)s::vector AS gap, row_number() OVER (ORDER BY r.embedding <=> %(vector)s::vector) AS n
    FROM records r WHERE %(meaning)s AND r.embedding IS NOT NULL AND {where} ORDER BY gap LIMIT 60) z WHERE gap < 0.5),
fused AS (SELECT id, sum(1.0 / (50 + n)) AS score FROM (
    SELECT * FROM word UNION ALL SELECT * FROM page UNION ALL SELECT * FROM near) all_hits GROUP BY id)
SELECT {summary}, round(f.score::numeric, 5)::float AS score, left(r.search_text, 240) AS snippet
FROM fused f JOIN records r ON r.id = f.id JOIN documents d ON d.id = r.document_id ORDER BY f.score DESC, r.ord DESC LIMIT %(limit)s
"""


@router.get("/search")
def search(
    who: Actor,
    f: Annotated[Filters, Depends()],
    q: Annotated[str, Query(min_length=1, max_length=300)],
    mode: Literal["hybrid", "keyword", "semantic"] = "hybrid",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> dict:
    like = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    args = {
        **f.args,
        "q": q,
        "like": like,
        "limit": limit,
        "words": mode != "semantic",
        "meaning": mode != "keyword",
        "vector": embed_query(q) if mode != "keyword" else None,
    }
    with tx() as conn:
        conn.execute("SET LOCAL hnsw.ef_search = 100")
        rows = conn.execute(_SEARCH.format(where=f.where, summary=SUMMARY), args).fetchall()
    return {"records": rows, "mode": mode}


@router.get("/records/export.csv")
def export(who: Actor, f: Annotated[Filters, Depends()]):
    names = ["filename", "page_from", "kind", *FIELDS, "status", "errors", "warnings"]
    with tx() as conn:
        rows = conn.execute(
            f"SELECT {SUMMARY} FROM records r JOIN documents d ON d.id = r.document_id WHERE {f.where} ORDER BY r.ord LIMIT 100000",  # noqa: S608
            f.args,
        ).fetchall()
    return csv_response("records.csv", names, ([r[n] for n in names] for r in rows))


def csv_response(filename: str, header: list[str], rows) -> StreamingResponse:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows([_cell(v) for v in row] for row in rows)
    return StreamingResponse(
        iter(["\ufeff" + out.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _cell(value):
    """Text from a document must not become a formula when the file is opened in Excel."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return plain(value) if value is not None else ""


@router.get("/records/{record_id}")
def get_record(who: Actor, record_id: UUID) -> dict:
    with tx() as conn:
        return _detail(conn, record_id)


def _detail(conn, record_id) -> dict:
    row = conn.execute(
        f"SELECT {SUMMARY}, r.evidence, r.created_at, r.updated_at FROM records r JOIN documents d ON d.id = r.document_id "  # noqa: S608
        "WHERE r.id = %s",
        (record_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Record not found.")
    row["evidence"].pop("_", None)
    row["line_items"] = conn.execute(
        "SELECT line_no, description, quantity, unit_price, amount FROM line_items WHERE record_id = %s ORDER BY line_no",
        (record_id,),
    ).fetchall()
    row["issues"] = conn.execute(
        "SELECT code, severity, field, message, suggestion, related_record_id FROM issues WHERE record_id = %s "
        "ORDER BY array_position(ARRAY['error','warning','info'], severity), id",
        (record_id,),
    ).fetchall()
    row["history"] = conn.execute(
        "SELECT type, actor, message, data, created_at FROM events WHERE record_id = %s ORDER BY id DESC LIMIT 100",
        (record_id,),
    ).fetchall()
    for name, side in (("next_id", "> %s ORDER BY seq"), ("previous_id", "< %s ORDER BY seq DESC")):
        other = conn.execute(
            f"SELECT id FROM records WHERE document_id = %s AND seq {side} LIMIT 1", (row["document_id"], row["seq"])
        ).fetchone()  # noqa: S608
        row[name] = other["id"] if other else None
    return row


def _open_for_edit(conn, record_id: UUID, version: int):
    lock_records(conn)
    loaded = load(conn, record_id, lock=True)
    if loaded is None:
        raise HTTPException(404, "Record not found.")
    stage = conn.execute("SELECT stage FROM documents WHERE id = %s", (loaded[0]["document_id"],)).fetchone()["stage"]
    if stage in ("queued", "reading", "extracting"):
        raise HTTPException(409, "This file is being read again and its records will be replaced. Edit the new ones.")
    if loaded[0]["version"] != version:
        raise HTTPException(409, "Someone else changed this record. Reload it and apply your change again.")
    return loaded


@router.patch("/records/{record_id}")
def correct(who: Actor, record_id: UUID, body: RecordPatch) -> dict:
    sent = body.model_dump(exclude_unset=True, exclude={"version"})
    with tx() as conn:
        row, x = _open_for_edit(conn, record_id, body.version)
        changes = {}
        for name in FIELDS:
            if name not in sent:
                continue
            new = sent[name] or None if isinstance(sent[name], str) else sent[name]
            if new == x.get(name):
                continue
            changes[name] = {"from": plain(x.get(name)), "to": plain(new)}
            before = x.evidence.get(name)
            x.drop(name)
            x.unreadable.pop(name, None)
            # The original reading stays in the audit trail; the page location stays useful.
            x.put(
                name,
                new,
                Evidence(
                    1.0,
                    before.text if before else "",
                    before.page if before else None,
                    before.box if before else None,
                    "manual",
                ),
            )
        if sent.get("kind") and sent["kind"] != x.kind:
            changes["kind"] = {"from": x.kind, "to": sent["kind"]}
            x.kind = sent["kind"]
        if sent.get("line_items") is not None:
            items = [Item(**i) for i in sent["line_items"]]
            if items != x.items:
                changes["line_items"] = {"from": len(x.items), "to": len(items)}
                x.items = items
        if changes:
            update_record(conn, record_id, x)
            # The search index follows the correction in the background; keyword search is already current.
            jobs.enqueue(conn, row["document_id"], "embed", {"from": row["seq"], "to": row["seq"]})
            log_event(
                conn,
                row["document_id"],
                "corrected",
                f"Corrected {', '.join(n.replace('_', ' ') for n in changes)}",
                record_id=record_id,
                actor=who,
                data=changes,
            )
        return _detail(conn, record_id)


@router.post("/records/{record_id}/approve")
def approve(who: Actor, record_id: UUID, body: ApproveIn) -> dict:
    with tx() as conn:
        row, _ = _open_for_edit(conn, record_id, body.version)
        remaining = conn.execute(
            "SELECT count(*) AS n FROM issues WHERE record_id = %s AND severity <> 'info'", (record_id,)
        ).fetchone()["n"]
        conn.execute(
            "UPDATE records SET status = 'approved', version = version + 1, updated_at = now() WHERE id = %s",
            (record_id,),
        )
        note = f" with {remaining} open issue{'s' if remaining != 1 else ''}" if remaining else ""
        log_event(conn, row["document_id"], "approved", f"Approved{note}", record_id=record_id, actor=who)
        return _detail(conn, record_id)
