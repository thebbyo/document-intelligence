from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb

from ..db import tx
from ..reconcile import COMPARED, reconcile
from ..security import actor
from .records import csv_response
from .schemas import ReconcileIn

router = APIRouter(prefix="/api/reconciliations", tags=["cross-check"])
Actor = Annotated[str, Depends(actor)]


@router.post("", status_code=201)
def create(who: Actor, body: ReconcileIn) -> dict:
    if set(body.left) & set(body.right):
        raise HTTPException(422, "The same document is on both sides.")
    with tx() as conn:
        docs = {
            r["id"]: r
            for r in conn.execute(
                "SELECT id, filename, status FROM documents WHERE id = ANY(%s)", ([*body.left, *body.right],)
            )
        }
        if len(docs) < len({*body.left, *body.right}):
            raise HTTPException(404, "One of the documents was not found.")
        waiting = [d["filename"] for d in docs.values() if d["status"] in ("queued", "processing")]
        if waiting:
            raise HTTPException(409, f"Still processing: {', '.join(waiting[:3])}. Try again when it is done.")
        left, right = (
            conn.execute(
                f"SELECT r.id, r.document_id, d.filename, r.page_from, r.invoice_number, {', '.join('r.' + c for c in COMPARED)} "  # noqa: S608
                "FROM records r JOIN documents d ON d.id = r.document_id WHERE r.document_id = ANY(%s) AND r.kind <> 'other' ORDER BY r.ord",
                (ids,),
            ).fetchall()
            for ids in (body.left, body.right)
        )
        lines: dict[UUID, list[dict]] = {}
        for i in conn.execute(
            "SELECT record_id, description, quantity, unit_price, amount FROM line_items "
            "WHERE record_id = ANY(%s) ORDER BY record_id, line_no",
            ([r["id"] for r in (*left, *right)],),
        ):
            lines.setdefault(i["record_id"], []).append(i)
        for r in (*left, *right):
            r["items"] = lines.get(r["id"], [])
        if not left or not right:
            raise HTTPException(422, "One side has no invoices to compare.")
        summary, rows = reconcile(left, right)
        for side, ids in (("left_files", body.left), ("right_files", body.right)):
            summary[side] = [docs[i]["filename"] for i in ids]
        return conn.execute(
            "INSERT INTO reconciliations (left_ids, right_ids, summary, rows, actor) VALUES (%s,%s,%s,%s,%s) RETURNING *",
            (body.left, body.right, Jsonb(summary), Jsonb(rows), who),
        ).fetchone()


@router.get("")
def recent(who: Actor) -> dict:
    with tx() as conn:
        return {
            "reconciliations": conn.execute(
                "SELECT id, summary, actor, created_at FROM reconciliations ORDER BY created_at DESC LIMIT 50"
            ).fetchall()
        }


@router.get("/{run_id}")
def get(who: Actor, run_id: UUID) -> dict:
    with tx() as conn:
        row = conn.execute("SELECT * FROM reconciliations WHERE id = %s", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Cross-check not found.")
    return row


@router.get("/{run_id}/export.csv")
def export(who: Actor, run_id: UUID):
    run = get(who, run_id)
    names = ("invoice_number", "total")
    header = [
        "status",
        *(f"{side}_{n}" for side in ("left", "right") for n in ("filename", *names)),
        "differences",
        "line_differences",
        "not_compared",
    ]
    rows = (
        [
            r["status"],
            *((r[side] or {}).get(n) for side in ("left", "right") for n in ("filename", *names)),
            "; ".join(f"{d['field']}: {d['left']} / {d['right']}" for d in r["differences"]),
            "; ".join(f"{d['line']}: {d['field']} {d['left']} / {d['right']}" for d in r.get("lines", ())),
            ", ".join(r.get("unchecked", ())),
        ]
        for r in run["rows"]
    )
    return csv_response("cross-check.csv", header, rows)
