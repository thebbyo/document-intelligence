"""Turns each public dataset's own labels into our field names."""

from datetime import datetime
from decimal import Decimal

from app.extract.numbers import parse_amount


def _money(text, decimal) -> Decimal | None:
    if isinstance(text, list):
        text = text[0] if text else None
    return parse_amount(str(text), decimal) if text not in (None, "") else None


def invoice(gt: dict) -> dict:
    """katanaml-org/invoices-donut-data-v1: decimal comma, month-first dates, name and address in one string."""
    head, foot = gt.get("header") or {}, gt.get("summary") or {}
    issued = head.get("invoice_date")
    items = gt.get("items") or []
    items = items if isinstance(items, list) else [items]
    return {
        "invoice_number": head.get("invoice_no"),
        "invoice_date": datetime.strptime(issued, "%m/%d/%Y").date().isoformat() if issued else None,
        "supplier_name": head.get("seller"),
        "customer_name": head.get("client"),
        "subtotal": _money(foot.get("total_net_worth"), ","),
        "tax": _money(foot.get("total_vat"), ","),
        "total": _money(foot.get("total_gross_worth"), ","),
        "currency": "USD" if foot else None,
        "items": [
            {
                "description": i.get("item_desc", ""),
                "quantity": _money(i.get("item_qty"), ","),
                "amount": _money(i.get("item_net_worth"), ","),
            }
            for i in items
        ],
    }


def receipt(gt: dict) -> dict:
    """naver-clova-ix/cord-v2: Indonesian receipts. No supplier or date labels are published."""
    # Rupiah receipts have no cents, so either mark groups thousands.
    whole = lambda t: _money(t, None)  # noqa: E731
    sub, total, menu = gt.get("sub_total") or {}, gt.get("total") or {}, gt.get("menu") or []
    sub = sub[0] if isinstance(sub, list) else sub
    total = total[0] if isinstance(total, list) else total
    menu = menu if isinstance(menu, list) else [menu]
    first = lambda v: v[0] if isinstance(v, list) else v  # noqa: E731
    return {
        "subtotal": whole(sub.get("subtotal_price")),
        "tax": whole(sub.get("tax_price")),
        "total": whole(total.get("total_price")),
        "items": [
            {"description": str(first(m.get("nm", ""))), "amount": whole(m.get("price"))}
            for m in menu
            if isinstance(m, dict) and m.get("price")
        ],
    }
