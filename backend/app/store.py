"""Saving records, and the checks that need to see other records."""

from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from .extract.model import FIELDS, Evidence, Extraction, Item, invoice_key, party_key
from .validate import Issue, validate

RECORD_LOCK = 727275


def log_event(
    conn: Connection, document_id, type_: str, message: str, *, record_id=None, actor="system", data=None
) -> None:
    conn.execute(
        "INSERT INTO events (document_id, record_id, type, actor, message, data) VALUES (%s,%s,%s,%s,%s,%s)",
        (document_id, record_id, type_, actor, message, Jsonb(data or {})),
    )


def search_text(x: Extraction) -> str:
    who = [f"{x.kind.replace('_', ' ')} {x.get('invoice_number') or ''}"]
    for name, word in (("supplier_name", "from"), ("customer_name", "to"), ("invoice_date", "dated")):
        if x.get(name) is not None:
            who.append(f"{word} {x.get(name)}")
    if x.get("total") is not None:
        who.append(f"total {x.get('total')} {x.get('currency') or ''}")
    goods = "; ".join(i.description for i in x.items if i.description)
    return f"{' '.join(' '.join(who).split())}. {goods}"[:6000].strip()


def lock_records(conn: Connection) -> None:
    """Taken before any record row lock, always in this order, so writers queue instead of deadlocking.

    It also means that when two files with the same invoice finish together, the second sees the first.
    """
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (RECORD_LOCK,))


def insert_records(conn: Connection, document_id, found: Sequence[tuple[Extraction, str, str | None]]) -> list[UUID]:
    """Rows of (extraction, origin, extra search text). Replaces the document's records in one go."""
    lock_records(conn)
    stale = [
        r["id"]
        for r in conn.execute(
            "SELECT DISTINCT i.record_id AS id FROM issues i JOIN records r ON r.id = i.related_record_id "
            "JOIN records mine ON mine.id = i.record_id WHERE r.document_id = %s AND mine.document_id <> %s",
            (document_id, document_id),
        )
    ]
    conn.execute("DELETE FROM records WHERE document_id = %s", (document_id,))
    ids = [uuid4() for _ in found]
    rows, items, issues = [], [], []
    for seq, (rid, (x, origin, extra)) in enumerate(zip(ids, found), 1):
        text = f"{search_text(x)} {extra or ''}".strip()[:8000]
        rows.append((rid, document_id, seq, origin, x.kind, x.page_from, x.page_to, *_columns(x), x.extractor, text))
        items += _item_rows(rid, x.items)
        issues += _issue_rows(rid, validate(x))
    names = ", ".join(_COLUMN_NAMES)
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO records (id, document_id, seq, origin, kind, page_from, page_to, {names}, extractor, search_text) "  # noqa: S608
            f"VALUES ({', '.join(['%s'] * (9 + len(_COLUMN_NAMES)))})",
            rows,
        )
        cur.executemany(_INSERT_ITEM, items)
        cur.executemany(_INSERT_ISSUE, issues)
    check_duplicates(conn, [*ids, *stale])
    refresh_status(conn, [*ids, *stale])
    return ids


_COLUMN_NAMES = (*FIELDS, "invoice_key", "supplier_key", "evidence")
_INSERT_ITEM = (
    "INSERT INTO line_items (record_id, line_no, description, quantity, unit_price, amount) VALUES (%s,%s,%s,%s,%s,%s)"
)
_INSERT_ISSUE = "INSERT INTO issues (record_id, code, severity, field, message, suggestion) VALUES (%s,%s,%s,%s,%s,%s)"


def _columns(x: Extraction) -> list:
    evidence = {k: v.dump() for k, v in x.evidence.items()}
    evidence["_"] = {"unreadable": x.unreadable, "rejected": x.rejected}
    return [
        *(x.get(f) for f in FIELDS),
        invoice_key(x.get("invoice_number")),
        party_key(x.get("supplier_name")),
        Jsonb(evidence),
    ]


def _item_rows(record_id, items: Iterable[Item]) -> list[tuple]:
    return [(record_id, n, i.description, i.quantity, i.unit_price, i.amount) for n, i in enumerate(items, 1)]


def _issue_rows(record_id, issues: Iterable[Issue]) -> list[tuple]:
    return [(record_id, i.code, i.severity, i.field, i.message, i.suggestion) for i in issues]


def load(conn: Connection, record_id, *, lock: bool = False) -> tuple[dict, Extraction] | None:
    row = conn.execute("SELECT * FROM records WHERE id = %s" + (" FOR UPDATE" if lock else ""), (record_id,)).fetchone()
    if row is None:
        return None
    evidence = dict(row["evidence"])
    extra = evidence.pop("_", {})
    x = Extraction(
        kind=row["kind"],
        page_from=row["page_from"],
        page_to=row["page_to"],
        extractor=row["extractor"],
        unreadable=extra.get("unreadable", {}),
        rejected=extra.get("rejected", {}),
    )
    x.values = {f: row[f] for f in FIELDS if row[f] is not None}
    x.evidence = {
        k: Evidence(
            v["confidence"], v["text"], v["page"], tuple(v["box"]) if v["box"] else None, v["source"], v.get("note")
        )
        for k, v in evidence.items()
    }
    x.items = [
        Item(r["description"], r["quantity"], r["unit_price"], r["amount"])
        for r in conn.execute("SELECT * FROM line_items WHERE record_id = %s ORDER BY line_no", (record_id,))
    ]
    return row, x


def update_record(conn: Connection, record_id, x: Extraction) -> None:
    """Saves changed values and re-runs every check, here and on records that pointed at this one."""
    lock_records(conn)
    sets = ", ".join(f"{n} = %s" for n in _COLUMN_NAMES)
    conn.execute(
        f"UPDATE records SET {sets}, kind = %s, extractor = %s, search_text = %s, embedding = NULL, "  # noqa: S608
        "version = version + 1, updated_at = now(), status = 'needs_review' WHERE id = %s",
        (*_columns(x), x.kind, x.extractor, search_text(x), record_id),
    )
    conn.execute("DELETE FROM line_items WHERE record_id = %s", (record_id,))
    conn.execute("DELETE FROM issues WHERE record_id = %s", (record_id,))
    with conn.cursor() as cur:
        cur.executemany(_INSERT_ITEM, _item_rows(record_id, x.items))
        cur.executemany(_INSERT_ISSUE, _issue_rows(record_id, validate(x)))
    linked = [
        r["id"]
        for r in conn.execute("SELECT DISTINCT record_id AS id FROM issues WHERE related_record_id = %s", (record_id,))
    ]
    twins = [
        r["id"]
        for r in conn.execute(
            "SELECT o.id FROM records r JOIN records o ON o.invoice_key = r.invoice_key AND o.id <> r.id AND o.ord > r.ord WHERE r.id = %s",
            (record_id,),
        )
    ]
    affected = list({record_id, *linked, *twins})
    check_duplicates(conn, affected)
    refresh_status(conn, affected)


# Only the later of two records is flagged, so the original stays clean.
_DUPLICATES = """
INSERT INTO issues (record_id, code, severity, field, message, related_record_id)
SELECT DISTINCT ON (r.id) r.id, m.code, m.severity, 'invoice_number', m.message || d.filename || '.', o.id
FROM records r
JOIN records o ON o.ord < r.ord AND o.origin = r.origin AND o.kind = r.kind
JOIN documents d ON d.id = o.document_id
JOIN documents mine ON mine.id = r.document_id
     AND (o.document_id = r.document_id OR r.origin = 'document' AND NOT d.is_copy AND NOT mine.is_copy)
CROSS JOIN LATERAL (
    SELECT 'duplicate_invoice' AS code, 'error' AS severity, 'Same supplier and invoice number as ' AS message, 1 AS rank
    WHERE o.invoice_key = r.invoice_key
      AND (o.supplier_key IS NULL OR r.supplier_key IS NULL OR similarity(o.supplier_key, r.supplier_key) > 0.45)
    UNION ALL
    SELECT 'possible_duplicate', 'warning', 'Same supplier, date and total as ', 2
    WHERE o.invoice_key IS DISTINCT FROM r.invoice_key AND o.supplier_key = r.supplier_key
      AND o.total = r.total AND o.invoice_date = r.invoice_date
) m
WHERE r.id = ANY(%(ids)s)
  AND (o.invoice_key = r.invoice_key OR (o.supplier_key = r.supplier_key AND o.total = r.total AND o.invoice_date = r.invoice_date))
ORDER BY r.id, m.rank, o.ord
"""


def check_duplicates(conn: Connection, ids: Sequence[UUID]) -> None:
    ids = list(ids)
    conn.execute(
        "DELETE FROM issues WHERE record_id = ANY(%s) AND code IN ('duplicate_invoice','possible_duplicate')", (ids,)
    )
    conn.execute(_DUPLICATES, {"ids": ids})


def mark_copy(conn: Connection, document_id, is_copy: bool) -> None:
    lock_records(conn)
    conn.execute("UPDATE documents SET is_copy = %s WHERE id = %s", (is_copy, document_id))
    ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM records WHERE document_id = %(id)s UNION SELECT o.id FROM records r JOIN records o ON o.invoice_key = r.invoice_key "
            "OR (o.supplier_key = r.supplier_key AND o.total = r.total AND o.invoice_date = r.invoice_date) WHERE r.document_id = %(id)s",
            {"id": document_id},
        )
    ]
    check_duplicates(conn, ids)
    refresh_status(conn, ids)


def refresh_status(conn: Connection, ids: Sequence[UUID]) -> None:
    """A person's approval is never undone by a recheck; editing the record is what reopens it."""
    conn.execute(
        "UPDATE records r SET status = CASE WHEN EXISTS (SELECT 1 FROM issues i WHERE i.record_id = r.id AND i.severity <> 'info') "
        "THEN 'needs_review' ELSE 'valid' END WHERE r.id = ANY(%s) AND r.status <> 'approved'",
        (list(ids),),
    )


def plain(value):
    """JSON-safe form used in the audit trail."""
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return value.isoformat() if isinstance(value, date) else value
