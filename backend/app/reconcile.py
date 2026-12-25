"""Cross-checks two sets of invoices: PDF against PDF, or PDF against Excel."""

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal

from rapidfuzz import fuzz

from .extract.model import invoice_key, party_key

COMPARED = ("invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
LINE_FIELDS = ("quantity", "unit_price", "amount")
MONEY = {"subtotal", "tax", "total"}
CENT = Decimal("0.02")
NAME_MATCH = 85
LINE_MATCH = 80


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
        k = key(a)
        # Two suppliers can both have an invoice 1001: drop the other supplier's, then take what agrees on most.
        options = [o for o in index.get(k, ()) if not _strangers(a, o)] if k is not None else []
        if not options:
            continue
        b = max(options, key=lambda o: _agreement(a, o))
        index[k].remove(b)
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


def _strangers(a: dict, b: dict) -> bool:
    """Another supplier and another total: only the number is shared, and suppliers number independently.

    One of the two alone is an error to report, not a reason to keep the invoices apart.
    """

    def differs(name: str) -> bool:
        return a[name] is not None and b[name] is not None and not same(name, a[name], b[name])

    return differs("supplier_name") and differs("total")


def _agreement(a: dict, b: dict) -> int:
    return sum(a[n] is not None and b[n] is not None and same(n, a[n], b[n]) for n in COMPARED)


def compare_lines(left: list[dict], right: list[dict]) -> list[dict]:
    """Pairs lines by what they describe and reports each quantity, price or amount that differs.

    The order of lines does not matter. When the same goods are listed twice, the closest numbers are paired.
    """
    pairs: list[tuple[dict, dict]] = []
    open_right = {n: (_words(b), b) for n, b in enumerate(right)}
    same_words = defaultdict(set)
    for n, (words, _) in open_right.items():
        same_words[words].add(n)

    def pair(a: dict, options: Iterable[int]) -> None:
        n = max(sorted(options), key=lambda o: sum(_line_same(f, a[f], right[o][f]) for f in LINE_FIELDS))
        words, b = open_right.pop(n)
        same_words[words].remove(n)
        pairs.append((a, b))

    # Same words first, so that a merely similar line cannot take the place of the right one.
    rest, alone = [], []
    for a in left:
        words = _words(a)
        if words and same_words[words]:
            pair(a, same_words[words])
        else:
            rest.append((words, a))
    for words, a in rest:
        scores = {n: fuzz.token_sort_ratio(words, w) for n, (w, _) in open_right.items()} if words else {}
        best = max(scores.values(), default=0)
        if best >= LINE_MATCH:
            pair(a, [n for n, s in scores.items() if s == best])
        else:
            alone.append(a)

    out = [
        {"line": a["description"], "field": n, "left": _plain(a[n]), "right": _plain(b[n])}
        for a, b in pairs
        for n in LINE_FIELDS
        if a[n] is not None and b[n] is not None and not _line_same(n, a[n], b[n])
    ]
    out += [{"line": a["description"], "field": "line", "left": _plain(a["amount"]), "right": None} for a in alone]
    out += [
        {"line": b["description"], "field": "line", "left": None, "right": _plain(b["amount"])}
        for _, b in open_right.values()
    ]
    return out


def _line_same(name: str, a, b) -> bool:
    if a is None or b is None:
        return False
    return a == b if name == "quantity" else abs(a - b) <= CENT


def _words(line: dict) -> str:
    return " ".join("".join(c if c.isalnum() else " " for c in (line["description"] or "").lower()).split())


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
    items_a, items_b = a.get("items") or [], b.get("items") or []
    lines = compare_lines(items_a, items_b) if items_a and items_b else []
    if bool(items_a) != bool(items_b):
        unchecked.append("line_items")
    # Without two totals the amounts were never compared, so it must not read as agreement.
    totals = a["total"] is not None and b["total"] is not None
    if not totals and "total" not in unchecked:
        unchecked.append("total")
    return {
        "status": "mismatch" if differences or lines else "match" if totals else "unverified",
        "how": how,
        "left": _side(a),
        "right": _side(b),
        "differences": differences,
        "lines": lines,
        "unchecked": unchecked,
    }


def _side(r: dict) -> dict:
    return {k: _plain(r[k]) for k in ("id", "document_id", "filename", "page_from", "invoice_number", *COMPARED)}


def _plain(v):
    return v if v is None or isinstance(v, (int, str)) else str(v)
