"""Makes labelled business documents in every supported format, repeatably from a seed."""

import io
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pypdfium2 as pdfium
from openpyxl import Workbook
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

SUPPLIERS = [
    "Northwind Traders Ltd",
    "Blue Harbor Logistics LLC",
    "Kestrel Office Supplies",
    "Helvetia Precision AG",
    "Greenfield Produce Co",
    "Atlas Print & Packaging",
    "Orion Data Services Inc",
    "Maple Ridge Catering",
    "Sterling Electrical Wholesale",
    "Vantage Medical Supply",
]
CUSTOMERS = [
    "Harrow & Finch Holdings",
    "Lakeside Community Clinic",
    "Pembroke Engineering",
    "Summit Outdoor Retail",
    "Cedar Grove School District",
    "Brightwater Hotels Group",
    "Ironbridge Construction",
    "Juniper Research Institute",
]
GOODS = [
    "A4 copier paper 80gsm, box",
    "Wireless keyboard, black",
    "Quarterly maintenance visit",
    "Cardboard cartons 40x30x20",
    "Safety gloves, nitrile L",
    "LED panel 600x600 40W",
    "Cloud backup licence, annual",
    "Fresh fruit delivery",
    "Stainless steel hex bolts M8",
    "Courier service, next day",
    "Printer toner cartridge",
    "Conference room hire, half day",
    "Copper cable 2.5mm, 100m",
    "Hand sanitiser 5L",
    "Ergonomic desk chair",
]
STREETS = ["14 Quay Street", "820 Market Avenue", "7 Station Road", "255 Foundry Lane", "39 Elm Court"]
CITIES = ["Bristol BS1 4DJ", "Portland, OR 97204", "Leeds LS1 5QS", "Austin, TX 78701", "Dublin D02 X285"]


@dataclass
class Truth:
    invoice_number: str
    invoice_date: date
    supplier_name: str
    customer_name: str
    currency: str
    items: list[dict]
    subtotal: Decimal
    tax: Decimal
    total: Decimal
    discount: Decimal | None = None
    shipping: Decimal | None = None
    rate: int = 20
    style: int = 0
    extra: dict = field(default_factory=dict)


def make(seed: int, style: int | None = None, lines: int | None = None) -> Truth:
    r = random.Random(seed)
    style = r.randrange(4) if style is None else style
    items = []
    for name in (
        r.sample(GOODS, lines or r.randint(1, 7))
        if (lines or 1) <= len(GOODS)
        else [r.choice(GOODS) for _ in range(lines)]
    ):
        qty, price = Decimal(r.randint(1, 24)), Decimal(r.randint(150, 90_000)) / 100
        items.append({"description": name, "quantity": qty, "unit_price": price, "amount": qty * price})
    subtotal = sum(i["amount"] for i in items)
    discount = (subtotal * Decimal("0.05")).quantize(Decimal("0.01")) if style == 3 else None
    shipping = Decimal(r.randint(500, 4500)) / 100 if style == 3 else None
    rate = r.choice([5, 8, 10, 19, 20])
    tax = ((subtotal - (discount or 0)) * rate / 100).quantize(Decimal("0.01"))
    total = subtotal - (discount or 0) + tax + (shipping or 0)
    currency = [r.choice(["GBP", "USD"]), "EUR", r.choice(["USD", "GBP"]), "USD"][style]
    number = [
        f"INV-{2024 + seed % 3}-{seed % 10000:04d}",
        f"RE{100000 + seed}",
        f"{seed % 900 + 100}-{r.randint(1000, 9999)}",
        f"NW{r.randint(10, 99)}/{seed:05d}",
    ][style]
    return Truth(
        number,
        date(2025, 1, 1) + timedelta(days=r.randint(0, 600)),
        r.choice(SUPPLIERS),
        r.choice(CUSTOMERS),
        currency,
        items,
        subtotal,
        tax,
        total,
        discount,
        shipping,
        rate,
        style,
        {"address": [r.choice(STREETS), r.choice(CITIES)], "address2": [r.choice(STREETS), r.choice(CITIES)]},
    )


SIGN = {"GBP": "£", "USD": "$", "EUR": "€"}


def money(v: Decimal, style: int) -> str:
    text = f"{v:,.2f}"
    return text.translate(str.maketrans(",.", ".,")) if style == 1 else text


def day(d: date, style: int) -> str:
    return [d.strftime("%d %B %Y"), d.strftime("%d.%m.%Y"), d.strftime("%b %d, %Y"), d.strftime("%m/%d/%Y")][style]


# --- PDF ------------------------------------------------------------------


def draw(c: Canvas, t: Truth) -> None:
    """Draws one invoice, over as many pages as its lines need, and ends the last page."""
    [_classic, _european, _modern, _american][t.style](c, t)


def pdf(*truths: Truth) -> bytes:
    out = io.BytesIO()
    c = Canvas(out, pagesize=A4)
    for t in truths:
        draw(c, t)
    c.save()
    return out.getvalue()


def _table(c: Canvas, t: Truth, y: float, heads: list[tuple[str, float, bool]], cells) -> float:
    def header(y):
        c.setFont("Helvetica-Bold", 9)
        for text, x, right in heads:
            (c.drawRightString if right else c.drawString)(x, y, text)
        c.line(45, y - 5, 550, y - 5)
        return y - 20

    y = header(y)
    for n, item in enumerate(t.items, 1):
        if y < 90:
            c.setFont("Helvetica", 8)
            c.drawString(45, 40, f"{t.supplier_name}, continued on next page")
            c.showPage()
            y = header(790)
        c.setFont("Helvetica", 9)
        for text, (_, x, right) in zip(cells(n, item), heads):
            (c.drawRightString if right else c.drawString)(x, y, text)
        y -= 17
    if y < 190:
        c.showPage()
        y = 780
    return y - 12


def _totals(c: Canvas, rows: list[tuple[str, str]], y: float, x: float = 400) -> float:
    for n, (label, value) in enumerate(rows):
        c.setFont("Helvetica-Bold" if n == len(rows) - 1 else "Helvetica", 10)
        c.drawString(x, y, label)
        c.drawRightString(550, y, value)
        y -= 17
    return y


def _classic(c: Canvas, t: Truth) -> None:
    s = SIGN[t.currency]
    c.setFont("Helvetica-Bold", 16)
    c.drawString(45, 790, t.supplier_name)
    c.setFont("Helvetica", 9)
    for n, line in enumerate(t.extra["address"]):
        c.drawString(45, 774 - 12 * n, line)
    c.setFont("Helvetica-Bold", 20)
    c.drawRightString(550, 790, "INVOICE")
    c.setFont("Helvetica", 10)
    due = t.invoice_date + timedelta(days=30)
    for n, (a, b) in enumerate(
        [("Invoice No:", t.invoice_number), ("Invoice Date:", day(t.invoice_date, 0)), ("Due Date:", day(due, 0))]
    ):
        c.drawString(380, 765 - 14 * n, a)
        c.drawRightString(550, 765 - 14 * n, b)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(45, 710, "Bill To:")
    c.setFont("Helvetica", 10)
    for n, line in enumerate([t.customer_name, *t.extra["address2"]]):
        c.drawString(45, 696 - 13 * n, line)
    y = _table(
        c,
        t,
        630,
        [("Description", 45, False), ("Qty", 340, True), ("Unit Price", 430, True), ("Amount", 550, True)],
        lambda n, i: (i["description"], f"{i['quantity']}", money(i["unit_price"], 0), money(i["amount"], 0)),
    )
    _totals(
        c,
        [
            ("Subtotal", s + money(t.subtotal, 0)),
            (f"VAT ({t.rate}%)", s + money(t.tax, 0)),
            ("Total", s + money(t.total, 0)),
        ],
        y,
    )
    c.showPage()


def _european(c: Canvas, t: Truth) -> None:
    c.setFont("Helvetica-Bold", 14)
    c.drawString(45, 795, "TAX INVOICE")
    c.setFont("Helvetica-Bold", 9)
    c.drawString(45, 765, "From:")
    c.drawString(300, 765, "To:")
    c.setFont("Helvetica", 10)
    for x, name, addr in ((45, t.supplier_name, "address"), (300, t.customer_name, "address2")):
        for n, line in enumerate([name, *t.extra[addr]]):
            c.drawString(x, 750 - 13 * n, line)
    c.drawString(45, 690, f"Invoice number: {t.invoice_number}")
    c.drawString(45, 676, f"Date of issue: {day(t.invoice_date, 1)}")
    c.drawString(300, 690, "VAT ID: DE811907980")
    y = _table(
        c,
        t,
        640,
        [
            ("Pos", 45, False),
            ("Description", 75, False),
            ("Quantity", 330, True),
            ("Net price", 420, True),
            ("Net amount", 550, True),
        ],
        lambda n, i: (
            str(n),
            i["description"],
            money(i["quantity"], 1),
            money(i["unit_price"], 1),
            money(i["amount"], 1),
        ),
    )
    _totals(
        c,
        [
            ("Net total", f"{money(t.subtotal, 1)} EUR"),
            (f"VAT {t.rate}%", f"{money(t.tax, 1)} EUR"),
            ("Total amount due", f"{money(t.total, 1)} EUR"),
        ],
        y,
        350,
    )
    c.showPage()


def _modern(c: Canvas, t: Truth) -> None:
    s = SIGN[t.currency]
    c.setFont("Helvetica-Bold", 18)
    c.drawString(45, 790, t.supplier_name)
    c.setFont("Helvetica", 8)
    for x, label, value in (
        (45, "Invoice number", t.invoice_number),
        (200, "Issue date", day(t.invoice_date, 2)),
        (350, "Payment due", day(t.invoice_date + timedelta(days=14), 2)),
    ):
        c.setFont("Helvetica", 8)
        c.drawString(x, 750, label)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(x, 735, value)
    c.setFont("Helvetica", 8)
    c.drawString(45, 700, "Billed to")
    c.setFont("Helvetica-Bold", 11)
    c.drawString(45, 685, t.customer_name)
    y = _table(
        c,
        t,
        640,
        [("Item", 45, False), ("Units", 340, True), ("Rate", 430, True), ("Total", 550, True)],
        lambda n, i: (i["description"], f"{i['quantity']}", s + money(i["unit_price"], 0), s + money(i["amount"], 0)),
    )
    _totals(
        c,
        [
            ("Sub-total", s + money(t.subtotal, 0)),
            (f"Tax @ {t.rate}%", s + money(t.tax, 0)),
            (f"Amount due ({t.currency})", s + money(t.total, 0)),
        ],
        y,
    )
    c.showPage()


def _american(c: Canvas, t: Truth) -> None:
    c.setFont("Times-Bold", 22)
    c.drawString(45, 790, "Invoice")
    c.setFont("Times-Bold", 12)
    c.drawString(45, 765, t.supplier_name)
    c.setFont("Times-Roman", 11)
    c.drawString(330, 790, f"Invoice #: {t.invoice_number}")
    c.drawString(330, 775, f"Date: {day(t.invoice_date, 3)}")
    c.drawString(330, 760, "Order date: 12/31/2024")
    c.drawString(330, 745, "PO Number: 4500-118")
    c.setFont("Times-Bold", 11)
    c.drawString(45, 715, "SOLD TO")
    c.drawString(330, 715, "SHIP TO")
    c.setFont("Times-Roman", 11)
    for n, line in enumerate([t.customer_name, *t.extra["address2"]]):
        c.drawString(45, 700 - 13 * n, line)
        c.drawString(330, 700 - 13 * n, line if n else "Receiving Dock 3")
    y = _table(
        c,
        t,
        640,
        [("Qty", 60, True), ("Item description", 80, False), ("Price each", 440, True), ("Line total", 550, True)],
        lambda n, i: (f"{i['quantity']}", i["description"], money(i["unit_price"], 3), money(i["amount"], 3)),
    )
    _totals(
        c,
        [
            ("Subtotal", money(t.subtotal, 3)),
            ("Discount (5%)", f"-{money(t.discount, 3)}"),
            (f"Sales tax {t.rate}%", money(t.tax, 3)),
            ("Shipping", money(t.shipping, 3)),
            ("TOTAL DUE", f"USD {money(t.total, 3)}"),
        ],
        y,
    )
    c.showPage()


# --- pictures -------------------------------------------------------------


def pictures(data: bytes, dpi: int = 200) -> list[Image.Image]:
    book = pdfium.PdfDocument(data)
    try:
        return [p.render(scale=dpi / 72).to_pil().convert("RGB") for p in book]
    finally:
        book.close()


def degrade(im: Image.Image, seed: int, level: int = 1) -> Image.Image:
    """Level 1 is an office scanner. Level 2 is a poor phone photo: tilt, blur, shade and noise."""
    r, rng = random.Random(seed), np.random.default_rng(seed)
    tilt = r.uniform(0.4, 1.0) if level == 1 else r.uniform(2.0, 4.0)
    im = im.rotate(tilt * r.choice([-1, 1]), expand=True, fillcolor=(255, 255, 255), resample=Image.Resampling.BICUBIC)
    im = im.filter(ImageFilter.GaussianBlur(0.5 if level == 1 else 1.1))
    a = np.asarray(im).astype(np.float32)
    a += rng.normal(0, 5 if level == 1 else 14, a.shape)
    if level == 2:
        shade = np.linspace(1.0, 0.62, a.shape[1])[None, :, None] * np.linspace(1.0, 0.85, a.shape[0])[:, None, None]
        a *= shade
    return Image.fromarray(a.clip(0, 255).astype(np.uint8))


def image_bytes(images: list[Image.Image], fmt: str, **kw) -> bytes:
    out = io.BytesIO()
    more = {"save_all": True, "append_images": images[1:]} if fmt == "TIFF" and len(images) > 1 else {}
    images[0].save(out, fmt, **more, **kw)
    return out.getvalue()


def scanned_pdf(images: list[Image.Image]) -> bytes:
    out = io.BytesIO()
    images[0].save(out, "PDF", save_all=True, append_images=images[1:], resolution=200)
    return out.getvalue()


# --- spreadsheets ---------------------------------------------------------

REGISTER = [
    "Invoice No",
    "Invoice Date",
    "Supplier",
    "Customer",
    "Subtotal",
    "Discount",
    "Shipping",
    "Tax",
    "Total",
    "Currency",
]


def register_rows(truths: list[Truth]) -> list[list]:
    return [
        [
            t.invoice_number,
            t.invoice_date,
            t.supplier_name,
            t.customer_name,
            t.subtotal,
            t.discount,
            t.shipping,
            t.tax,
            t.total,
            t.currency,
        ]
        for t in truths
    ]


def register_xlsx(truths: list[Truth], title: str = "Purchase register", second: list[Truth] | None = None) -> bytes:
    book = Workbook()
    for n, group in enumerate([truths, second] if second else [truths]):
        ws = book.active if n == 0 else book.create_sheet()
        ws.title = f"Register {n + 1}"
        ws.append([title])
        ws.append([])
        ws.append(REGISTER)
        for row in register_rows(group):
            ws.append(row)
    return _book_bytes(book)


def form_xlsx(t: Truth) -> bytes:
    """One invoice drawn as a form, the way people do it by hand in Excel."""
    book = Workbook()
    ws = book.active
    ws.title = "Invoice"
    ws["A1"], ws["D1"] = t.supplier_name, "INVOICE"
    ws["A3"], ws["B3"] = "Invoice No:", t.invoice_number
    ws["A4"], ws["B4"] = "Invoice Date:", t.invoice_date
    ws["A6"], ws["A7"] = "Bill To:", t.customer_name
    for c, h in enumerate(["Description", "Qty", "Unit Price", "Amount"], 1):
        ws.cell(9, c, h)
    n = 10
    for i in t.items:
        for c, k in enumerate(["description", "quantity", "unit_price", "amount"], 1):
            ws.cell(n, c, i[k])
        n += 1
    for label, value in (("Subtotal", t.subtotal), ("VAT", t.tax), (f"Total {t.currency}", t.total)):
        n += 1
        ws.cell(n, 3, label)
        ws.cell(n, 4, value)
    return _book_bytes(book)


def _book_bytes(book: Workbook) -> bytes:
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def register_xls(truths: list[Truth]) -> bytes:
    import xlwt

    book = xlwt.Workbook()
    ws = book.add_sheet("Register")
    dates = xlwt.easyxf(num_format_str="YYYY-MM-DD")
    for c, h in enumerate(REGISTER):
        ws.write(0, c, h)
    for n, row in enumerate(register_rows(truths), 1):
        for c, v in enumerate(row):
            if v is None:
                continue
            ws.write(n, c, float(v) if isinstance(v, Decimal) else v, *([dates] if isinstance(v, date) else []))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def lines_csv(truths: list[Truth], delimiter: str = ",", style: int = 0) -> bytes:
    """One row per line item, the usual accounting export."""
    import csv

    out = io.StringIO()
    w = csv.writer(out, delimiter=delimiter)
    w.writerow(
        [
            "invoice_number",
            "invoice_date",
            "supplier",
            "customer",
            "item",
            "qty",
            "unit_price",
            "line_total",
            "subtotal",
            "discount",
            "shipping",
            "tax",
            "total",
            "currency",
        ]
    )
    for t in truths:
        for i in t.items:
            w.writerow(
                [
                    t.invoice_number,
                    t.invoice_date.isoformat(),
                    t.supplier_name,
                    t.customer_name,
                    i["description"],
                    i["quantity"],
                    *(
                        "" if v is None else money(v, style)
                        for v in (i["unit_price"], i["amount"], t.subtotal, t.discount, t.shipping, t.tax, t.total)
                    ),
                    t.currency,
                ]
            )
    return out.getvalue().encode()
