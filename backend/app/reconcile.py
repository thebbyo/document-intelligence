"""Cross-checks two sets of invoices: PDF against PDF, or PDF against Excel."""

from collections import defaultdict
from decimal import Decimal

from rapidfuzz import fuzz

from .extract.model import invoice_key, party_key

COMPARED = ("invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
MONEY = {"subtotal", "tax", "total"}
CENT = Decimal("0.02")
NAME_MATCH = 85


def same(name: str, a, b) -> bool:
    if name in MONEY:
        return abs(a - b) <= CENT
    if name in ("supplier_name", "customer_name"):
        return fuzz.token_set_ratio(party_key(a) or "", party_key(b) or "") >= NAME_MATCH
    return a == b


def reconcile(left: list[dict], right: list[dict]) -> tuple[dict, list[dict]]:
    """Pairs records in three passes, strictest first, and reports every difference."""
    pairs: list[tuple[dict, dict, str]] = []
    open_left, open_right = list(left), list(right)
    for how, key in (("number", _by_number), ("amount_date_supplier", _by_sale)):
        pairs += _pair_exact(open_left, open_right, how, key)
    pairs += _pair_similar(open_left, open_right)

    rows = [_compare(a, b, how) for a, b, how in pairs]
    rows += [
        {"status": "missing_right", "how": None, "left": _side(r), "right": None, "differences": []} for r in open_left
    ]
    rows += [
        {"status": "missing_left", "how": None, "left": None, "right": _side(r), "differences": []} for r in open_right
    ]
    order = {"mismatch": 0, "missing_right": 1, "missing_left": 2, "unverified": 3, "match": 4}
    rows.sort(key=lambda r: (order[r["status"]], (r["left"] or r["right"])["invoice_number"] or ""))
    summary = {s: sum(r["status"] == s for r in rows) for s in order}
    summary["totals"] = _totals(left, right)
    summary["left_count"], summary["right_count"] = len(left), len(right)
    return summary, rows


def _totals(left: list[dict], right: list[dict]) -> list[dict]:
    """One line per currency: pounds and dollars are never added together."""
    sums: dict[str, list[Decimal]] = {}
    for side, records in enumerate((left, right)):
        for r in records:
            sums.setdefault(r["currency"] or "unknown", [Decimal(0), Decimal(0)])[side] += r["total"] or 0
    return [{"currency": c, "left": str(a), "right": str(b), "gap": str(a - b)} for c, (a, b) in sorted(sums.items())]


def _by_number(r: dict):
    return invoice_key(r["invoice_number"])


def _by_sale(r: dict):
    if r["total"] is None or r["invoice_date"] is None or not r["supplier_name"]:
        return None
    return r["total"], r["invoice_date"], party_key(r["supplier_name"])


def _pair_exact(left: list[dict], right: list[dict], how: str, key) -> list[tuple[dict, dict, str]]:
    index = defaultdict(list)
    for r in right:
        if (k := key(r)) is not None:
            index[k].append(r)
    pairs = []
    for a in list(left):
        options = index.get(key(a)) if key(a) is not None else None
        if not options:
            continue
        # Two suppliers can both have an invoice 1001; prefer the option that agrees on most fields.
        b = max(options, key=lambda o: _agreement(a, o))
        options.remove(b)
        left.remove(a)
        right.remove(b)
        pairs.append((a, b, how))
    return pairs


def _pair_similar(left: list[dict], right: list[dict]) -> list[tuple[dict, dict, str]]:
    """One misread or mistyped character in the number, backed up by an equal total."""
    by_total = defaultdict(list)
    for r in right:
        if r["total"] is not None and r["invoice_number"]:
            by_total[r["total"]].append(r)
    pairs = []
    for a in list(left):
        if a["total"] is None or not a["invoice_number"]:
            continue
        scored = [(fuzz.ratio(_by_number(a), _by_number(b)), b) for b in by_total.get(a["total"], [])]
        score, b = max(scored, key=lambda s: s[0], default=(0, None))
        if score < 75:
            continue
        by_total[a["total"]].remove(b)
        left.remove(a)
        right.remove(b)
        pairs.append((a, b, "similar_number"))
    return pairs


def _agreement(a: dict, b: dict) -> int:
    return sum(a[n] is not None and b[n] is not None and same(n, a[n], b[n]) for n in COMPARED)


def _compare(a: dict, b: dict, how: str) -> dict:
    differences = [
        {"field": n, "left": _plain(a[n]), "right": _plain(b[n])}
        for n in COMPARED
        if a[n] is not None and b[n] is not None and not same(n, a[n], b[n])
    ]
    if how != "number":
        differences.insert(0, {"field": "invoice_number", "left": a["invoice_number"], "right": b["invoice_number"]})
    # A register often has no customer or tax column. That is not a disagreement, but it is worth showing.
    unchecked = [n for n in COMPARED if (a[n] is None) != (b[n] is None)]
    # Without two totals the amounts were never compared, so it must not read as agreement.
    totals = a["total"] is not None and b["total"] is not None
    if not totals and "total" not in unchecked:
        unchecked.append("total")
    return {
        "status": "mismatch" if differences else "match" if totals else "unverified",
        "how": how,
        "left": _side(a),
        "right": _side(b),
        "differences": differences,
        "unchecked": unchecked,
    }


def _side(r: dict) -> dict:
    return {k: _plain(r[k]) for k in ("id", "document_id", "filename", "page_from", "invoice_number", *COMPARED)}


def _plain(v):
    return v if v is None or isinstance(v, (int, str)) else str(v)
